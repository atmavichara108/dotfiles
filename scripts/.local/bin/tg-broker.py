#!/usr/bin/env python3
"""tg-broker — единственный владелец ключа Telegram (один вход на аккаунт).

Зачем: ключ Telegram умирает навсегда (AuthKeyDuplicated), если им пользуются
два потребителя одновременно из разных точек выхода. До 02.12.2026 каждый
канал держал свою копию ключа (portal/serp/dv/ssa + «*-guard.session»), и любая
пара «сторож + чтение» убивала вход. Факт 02.12.2026: все четыре профиля
(ssa, portal, serp, dv) оказались мёртвыми копиями двух ключей.

Правило теперь: файл `~/.local/state/tg-auth/account.session` открывает ТОЛЬКО
этот процесс, под эксклюзивной блокировкой. Все остальные (чтение, отправка,
сторожа) ходят к нему через локальный сокет и никогда не трогают сессию сами.
Один ключ обслуживает ВСЕ каналы: профиль задаётся именем в запросе.

Протокол: одна строка JSON на запрос, ответ — одна строка JSON.
  {"op":"ping"}
  {"op":"whoami"}
  {"op":"topics","profile":"portal"}
  {"op":"read","profile":"serp","target":186,"limit":20,"min_id":0}
  {"op":"send","profile":"ssa","target":33,"text":"..."}
  {"op":"watch","profile":"ssa","target":33}   — поток событий, соединение живёт
"""
import asyncio
import fcntl
import json
import os
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402

MSK_OFFSET = 3 * 3600
PREVIEW = 200


def _expand(p):
    return os.path.expanduser(p)


def _session_inodes():
    """Канонические пары (st_dev, st_ino) файлов сессии.

    Все профили ссылаются на AUTH_SESSION (по константе, не по списку строк);
    session из каждого профиля попадает в тот же набор. Идентичность inode
    ловит жёсткие ссылки и symlink-подмены на тот же файл: hardlink на
    account.session даст ту же (st_dev, st_ino), что и сам файл сессии.
    """
    paths = {os.path.abspath(os.path.expanduser(tg_profile.AUTH_SESSION))}
    for prof in tg_profile.PROFILES.values():
        s = prof.get("session")
        if s:
            paths.add(os.path.abspath(os.path.expanduser(s)))
    inodes = set()
    for p in paths:
        try:
            st = os.stat(p, follow_symlinks=False)
        except OSError:
            continue
        inodes.add((st.st_dev, st.st_ino))
    return inodes


def _topic_of(msg):
    rt = getattr(msg, "reply_to", None)
    if rt is None:
        return None
    top = getattr(rt, "reply_to_top_id", None)
    if top:
        return top
    if getattr(rt, "forum_topic", False):
        return getattr(rt, "reply_to_msg_id", None)
    return None


def _sender_name(msg):
    try:
        s = msg.sender
    except Exception:  # noqa: BLE001
        s = None
    if s is None:
        return str(getattr(msg, "sender_id", "") or "")
    name = (getattr(s, "username", "") or
            f"{getattr(s, 'first_name', '')} {getattr(s, 'last_name', '')}".strip())
    return name or str(getattr(s, "id", ""))


def _row(msg, profile):
    chat_scope = bool(profile.get("chat_scope"))
    topic = _topic_of(msg)
    rt = getattr(msg, "reply_to", None)
    media = getattr(msg, "document", None) or getattr(msg, "photo", None)
    if media is not None:
        kind = "file"
        filename = ""
        mime = ""
        size = 0
        doc = getattr(msg, "document", None)
        if doc is not None:
            size = getattr(doc, "size", 0) or 0
            mime = getattr(doc, "mime_type", "") or ""
            for attr in getattr(doc, "attributes", []) or []:
                fn = getattr(attr, "file_name", None)
                if fn:
                    filename = fn
        elif getattr(msg, "photo", None) is not None:
            kind = "file"
            mime = "image/jpeg"
    elif msg.text:
        kind = "text"
        filename, mime, size = "", "", 0
    else:
        kind = "other"
        filename, mime, size = "", "", 0
    date = msg.date
    return {
        "id": msg.id,
        "topic": topic if chat_scope else topic,
        "reply_to_msg_id": getattr(rt, "reply_to_msg_id", None),
        "reply_to_top_id": getattr(rt, "reply_to_top_id", None),
        "quote_text": getattr(rt, "quote_text", None),
        "quote_offset": getattr(rt, "quote_offset", None),
        "from": _sender_name(msg),
        "date": date.isoformat() if date else "",
        "date_msk": (time.strftime("%Y-%m-%d %H:%M МСК",
                                   time.gmtime(date.timestamp() + MSK_OFFSET))
                     if date else ""),
        "type": kind,
        "filename": filename,
        "mime": mime,
        "size": size,
        "sha256": None,          # медиа не скачиваем: ключ только один, трафик зря
        "text_preview": (msg.text or "")[:PREVIEW],
    }


def _entities_from_dicts(items):
    """Разметка, переданная клиентом как список dict'ов → объекты Telethon.

    Нужна, чтобы форматирование не терялось при отправке через брокер (клиент
    сам сессию не открывает и объекты Telethon напрямую не передаст).
    """
    if not items:
        return None
    from telethon.tl import types
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("_")
        cls = getattr(types, name, None) if name else None
        if cls is None:
            continue
        try:
            out.append(cls(**{k: v for k, v in item.items() if k != "_"}))
        except Exception:  # noqa: BLE001 — неподдержанная сущность = без неё
            continue
    return out or None


class Broker:
    def __init__(self):
        self.profiles = {}
        for name, prof in tg_profile.PROFILES.items():
            env_file = _expand(prof["env_file"])
            try:
                env = tg_profile.load_env(env_file)
            except FileNotFoundError:
                env = {}
            self.profiles[name] = {"def": prof, "env": env}
        base = self.profiles["ssa"]["env"]
        self.api_id = base.get("TG_API_ID", "")
        self.api_hash = base.get("TG_API_HASH", "")
        if not self.api_id or not self.api_hash:
            sys.exit("tg-broker: нет TG_API_ID/TG_API_HASH в "
                     + _expand(tg_profile.PROFILES["ssa"]["env_file"]))
        self.proxy = tg_profile.parse_proxy(base.get("TG_PROXY", ""))
        self.client = None
        self.entities = {}       # profile -> entity (int)
        self.by_chat = {}        # chat_id -> [profile, ...]
        self.subscribers = []    # список (profile, asyncio.Queue)

    # --- жизненный цикл --------------------------------------------------
    async def start(self):
        from telethon import TelegramClient, events
        session = _expand(tg_profile.AUTH_SESSION)
        if not os.path.exists(session):
            sys.exit(f"tg-broker: нет файла авторизации {session} — сначала "
                     f"вход владельца (tg-login.py), затем запуск брокера")
        self.client = TelegramClient(session, int(self.api_id), self.api_hash,
                                     proxy=self.proxy)
        await self.client.connect()
        if not await self.client.is_user_authorized():
            sys.exit("tg-broker: сессия не авторизована — нужен вход (tg-login.py)")
        me = await self.client.get_me()
        print(f"tg-broker: вошёл как @{me.username} id={me.id}; сессия {session}",
              flush=True)

        for name, item in self.profiles.items():
            prof, env = item["def"], item["env"]
            raw = env.get(prof["group_key"]) or prof.get("group_default") or ""
            if not raw:
                print(f"tg-broker: профиль {name}: нет {prof['group_key']} — канал "
                      f"не обслуживается", flush=True)
                continue
            try:
                ent = await self.client.get_entity(int(raw))
            except Exception as exc:  # noqa: BLE001
                print(f"tg-broker: профиль {name}: чат {raw} не разрешён "
                      f"({type(exc).__name__}) — пропуск", flush=True)
                continue
            self.entities[name] = ent
            self.by_chat.setdefault(int(raw), []).append(name)
            print(f"tg-broker: канал {name} -> {raw}", flush=True)

        @self.client.on(events.NewMessage())
        async def _on_event(event):  # noqa: ANN001
            if not self.subscribers:
                return
            chat = event.chat_id
            names = self.by_chat.get(int(chat) if chat is not None else 0, [])
            msg = event.message
            for name in names:
                prof = self.profiles[name]["def"]
                payload = {"event": "message", "profile": name,
                           "out": bool(getattr(msg, "out", False)),
                           "row": _row(msg, prof)}
                for sub_profile, queue in list(self.subscribers):
                    if sub_profile == name:
                        queue.put_nowait(payload)

    async def close(self):
        if self.client:
            await self.client.disconnect()

    # --- операции --------------------------------------------------------
    def _prof(self, name):
        name = name or "ssa"
        if name not in self.profiles:
            raise ValueError(f"неизвестный профиль {name!r}")
        return self.profiles[name]["def"]

    def _entity(self, name):
        name = name or "ssa"
        if name not in self.entities:
            raise ValueError(f"канал {name!r} не подключён (нет чата в env)")
        return self.entities[name]

    def _require_target(self, prof, target):
        """Для целевого профиля (hr): цель обязательна и в белом списке.

        Проверка чисто локальная — без обращения к сети. Возвращает
        нормализованную цель или None для не-целевых профилей.
        """
        if prof.get("targeted"):
            if target in (None, "", "chat"):
                raise ValueError(
                    f"профиль {prof['name']}: цель (target) обязательна "
                    f"(@username или числовой id чата)")
            norm = tg_profile.normalize_target(target)
            allowed = tg_profile.load_targets(prof)
            if norm not in allowed:
                raise ValueError(
                    f"профиль {prof['name']}: цель {target!r} не в белом "
                    f"списке {prof.get('targets_file')} — отказ без сети")
            return norm
        return None

    async def _resolve_entity(self, profile, target):
        """Разрешить цель (@username или числовой id) в сущность Telethon.

        Резолв по сети на каждый вызов; при ошибке — честная ошибка,
        демон не падает (ловится в handle).
        """
        s = str(target).strip()
        if s.startswith("@"):
            s = s[1:]
        try:
            if s.lstrip("-").isdigit():
                return await self.client.get_entity(int(s))
            return await self.client.get_entity(s)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                f"не удалось разрешить цель {target!r}: "
                f"{type(exc).__name__}: {exc}")

    def _check_topic(self, prof, target, for_send=True):
        if target in (None, "", "chat"):
            if prof.get("chat_scope"):
                return None
            raise ValueError(f"профиль {prof['name']}: нужен явный топик")
        topic = int(target)
        if for_send:
            allowed = prof.get("allowed_topics")
            if allowed is not None and topic not in allowed:
                raise ValueError(f"профиль {prof['name']}: отправка только в "
                                 f"{sorted(allowed)}")
        else:
            scope = prof.get("read_topics")
            if scope is not None and topic not in scope:
                raise ValueError(f"профиль {prof['name']}: чтение только "
                                 f"{sorted(scope)}")
        return topic

    async def whoami(self):
        me = await self.client.get_me()
        return {"ok": True, "username": me.username, "id": me.id,
                "channels": sorted(self.entities)}

    async def admins(self, profile, chat):
        """Админы чата (для досмотра бета-канала портала)."""
        prof = self._prof(profile)
        from telethon.tl.types import ChannelParticipantsAdmins
        if prof.get("targeted"):
            # цель сверяется с белым списком ДО сети
            chat = self._require_target(prof, chat)
            ent = await self._resolve_entity(profile, chat)
        else:
            ent = await self.client.get_entity(int(chat))
        users = await self.client.get_participants(
            ent, filter=ChannelParticipantsAdmins())
        return {"ok": True, "users": [{"id": u.id} for u in users]}

    async def topics(self, profile):
        from telethon.tl.functions.messages import GetForumTopicsRequest
        ent = self._entity(profile)
        r = await self.client(GetForumTopicsRequest(
            peer=ent, offset_date=None, offset_id=0, offset_topic=0, limit=100))
        return {"ok": True, "topics": sorted(t.id for t in r.topics)}

    async def read(self, profile, target, limit=20, min_id=0):
        prof = self._prof(profile)
        if prof.get("targeted"):
            # hr-режим: цель — @username или числовой id, обязательна, в белом
            # списке (проверка локальная — без сети); сущность резолвится по
            # сети только после прохождения белого списка.
            target_norm = self._require_target(prof, target)
            ent = await self._resolve_entity(profile, target_norm)
            msgs = []
            async for m in self.client.iter_messages(
                    ent, limit=int(limit), min_id=int(min_id)):
                msgs.append(m)
            out = []
            for m in sorted(msgs, key=lambda x: x.id):
                row = _row(m, prof)
                out.append({"id": m.id, "topic": None, "date": row["date"],
                            "from": row["from"], "text": m.text or "",
                            "out": bool(getattr(m, "out", False)),
                            "row": row})
            return {"ok": True, "count": len(out), "messages": out}
        topic = self._check_topic(prof, target, for_send=False)
        ent = self._entity(profile)
        msgs = []
        async for m in self.client.iter_messages(
                ent, limit=int(limit), min_id=int(min_id),
                **({"reply_to": topic} if topic is not None else {})):
            msgs.append(m)
        out = []
        for m in sorted(msgs, key=lambda x: x.id):
            row = _row(m, prof)
            out.append({"id": m.id,
                        "topic": topic if topic is not None else row.get("topic"),
                        "date": row["date"],
                        "from": row["from"],
                        "text": m.text or "",
                        "out": bool(getattr(m, "out", False)),
                        "row": row})
        return {"ok": True, "count": len(out), "messages": out}

    async def send(self, profile, target, text, entities=None, reply_to=None):
        prof = self._prof(profile)
        if prof.get("targeted"):
            target_norm = self._require_target(prof, target)
            ent = await self._resolve_entity(profile, target_norm)
            topic = None
        else:
            topic = self._check_topic(prof, target, for_send=True)
            ent = self._entity(profile)
        if not (text or "").strip():
            raise ValueError("пустой текст — нечего отправлять")
        objs = _entities_from_dicts(entities)
        anchor = reply_to if reply_to is not None else topic
        sent = await self.client.send_message(ent, text,
                                             reply_to=anchor,
                                             parse_mode=None,
                                             formatting_entities=objs)
        return {"ok": True, "id": sent.id,
                "topic": topic, "target": target if prof.get("targeted") else None}

    async def send_file(self, profile, target, path, caption=None):
        prof = self._prof(profile)
        if prof.get("targeted"):
            target_norm = self._require_target(prof, target)
            ent = await self._resolve_entity(profile, target_norm)
            topic = None
        else:
            topic = self._check_topic(prof, target, for_send=True)
            ent = self._entity(profile)
        if path is None:
            raise ValueError("путь к файлу не передан (path)")
        path = os.path.expanduser(str(path))
        if not os.path.isabs(path):
            raise ValueError(f"путь к файлу должен быть абсолютным: {path!r}")
        if os.path.islink(path):
            raise ValueError(
                f"отказ: symlink не допускается как путь к файлу: {path!r}")
        real = os.path.realpath(path)
        if real != path:
            raise ValueError(
                f"отказ: путь содержит symlink или «..»: {path!r}")
        forbidden = (
            os.path.expanduser("~/.local/state/tg-auth"),
            os.path.expanduser("~/.secrets"),
            os.path.expanduser("~/.ssh"),
            os.path.expanduser("~/.gnupg"),
            "/proc", "/sys", "/dev", "/run", "/etc",
        )
        for root in forbidden:
            if real == root or real.startswith(root + os.sep):
                raise ValueError(
                    f"отказ: путь в запрещённом корне {root}: {real!r}")
        try:
            st = os.stat(real, follow_symlinks=False)
        except FileNotFoundError:
            raise ValueError(f"файл не существует: {path!r}")
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"путь не обычный файл: {path!r}")
        if (st.st_dev, st.st_ino) in _session_inodes():
            raise ValueError("файл сессии отправлять нельзя")
        name = os.path.basename(real)
        size = st.st_size
        sent = await self.client.send_file(ent, path, caption=caption)
        return {"ok": True, "id": getattr(sent, "id", None),
                "file": name, "size": size,
                "topic": topic, "target": target if prof.get("targeted") else None}

    async def watch(self, writer, profile, target):
        prof = self._prof(profile)
        if prof.get("targeted"):
            # hr: нет привязанного чата — поток событий недоступен,
            # используйте read(target=…)
            writer.write((json.dumps({"ok": False,
                        "error": "профиль hr: watch не поддерживается, "
                                 "используйте read(target=…)"},
                        ensure_ascii=False) + "\n").encode())
            await writer.drain()
            return
        self._check_topic(prof, target, for_send=False)
        self._entity(profile)
        queue: asyncio.Queue = asyncio.Queue()
        self.subscribers.append((profile, queue))
        try:
            while True:
                item = await queue.get()
                writer.write((json.dumps(item, ensure_ascii=False) + "\n").encode())
                await writer.drain()
        finally:
            try:
                self.subscribers.remove((profile, queue))
            except ValueError:
                pass

    async def handle(self, reader, writer):
        try:
            line = await reader.readline()
            if not line:
                return
            req = json.loads(line.decode() or "{}")
            op = req.get("op")
            profile = req.get("profile") or "ssa"
            if op == "ping":
                res = {"ok": True, "channels": sorted(self.entities)}
            elif op == "whoami":
                res = await self.whoami()
            elif op == "admins":
                res = await self.admins(profile, req.get("chat"))
            elif op == "topics":
                res = await self.topics(profile)
            elif op == "read":
                res = await self.read(profile, req.get("target"),
                                      req.get("limit", 20), req.get("min_id", 0))
            elif op == "send":
                res = await self.send(profile, req.get("target"),
                                      req.get("text", ""),
                                      req.get("entities"),
                                      req.get("reply_to"))
            elif op == "send_file":
                res = await self.send_file(profile, req.get("target"),
                                           req.get("path", ""),
                                           req.get("caption"))
            elif op == "watch":
                await self.watch(writer, profile, req.get("target"))
                return
            else:
                res = {"ok": False, "error": f"неизвестная операция {op!r}"}
            writer.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
            await writer.drain()
        except Exception as exc:  # noqa: BLE001 — один запрос не роняет брокер
            try:
                writer.write((json.dumps({"ok": False, "error": repr(exc)},
                                         ensure_ascii=False) + "\n").encode())
                await writer.drain()
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


async def amain():
    lock_path = _expand(tg_profile.AUTH_LOCK)
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("tg-broker: ключ уже занят другим процессом (сторож или вход) — "
                 "второй потребитель запрещён, это и убивает вход")

    broker = Broker()
    await broker.start()
    sock = _expand(tg_profile.BROKER_SOCKET)
    if os.path.exists(sock):
        os.unlink(sock)
    os.makedirs(os.path.dirname(sock), exist_ok=True)
    server = await asyncio.start_unix_server(broker.handle, path=sock)
    os.chmod(sock, 0o600)
    print(f"tg-broker: сокет {sock} — единственный канал к сессии", flush=True)
    try:
        async with server:
            await asyncio.gather(server.serve_forever(),
                                 broker.client.run_until_disconnected())
    finally:
        await broker.close()
        os.close(lock_fd)


if __name__ == "__main__":
    asyncio.run(amain())
