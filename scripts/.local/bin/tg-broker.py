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
  {"op":"read","profile":"portal","target":"t.me/+<hash>","limit":20}
  {"op":"resolve","address":"t.me/+<hash>"}   # адрес → id (проверка членства)
  {"op":"dialogs","limit":200}                # id + название диалогов профиля
  {"op":"send","profile":"ssa","target":33,"text":"..."}
  {"op":"watch","profile":"ssa","target":33}   — поток событий, соединение живёт
"""
import asyncio
import fcntl
import hashlib
import json
import mimetypes
import os
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402

MSK_OFFSET = 3 * 3600
PREVIEW = 200

# --- профиль hr: журнал наблюдений и обратный клапан отправок --------------
HR_STATE_DIR = os.path.expanduser("~/.local/state/hr-tg")
OBSERVED_PATH = os.path.join(HR_STATE_DIR, "observed.jsonl")
SEND_COUNTER_PATH = os.path.join(HR_STATE_DIR, "send-counter.json")
# Окна динамической цели (адрес из журнала наблюдений допускается без сети).
OBSERVED_SEND_WINDOW = 259200   # 3 суток — send / send_file
OBSERVED_READ_WINDOW = 604800   # 7 суток — read
SEND_LIMIT_PER_DAY = 15         # send + send_file в сутки на профиль hr
HEALTH_INTERVAL = 300           # сек: сверка «в чате новое vs доставленное»
DOWNLOAD_MAX_BYTES = 20 * 1024 * 1024  # лимит download (ЦУ: не больше 25 МБ)
# download_to — файлы релизов на хост, без потока через сокет (ЦУ 09.12).
HOST_DOWNLOAD_ROOT = os.path.expanduser(
    os.environ.get("TG_HOST_DOWNLOAD_ROOT", "~/Downloads/mcode-candidates"))
HOST_DOWNLOAD_MAX_BYTES = 3 * 1024 * 1024 * 1024
HOST_DOWNLOAD_EXT = (".appimage", ".exe", ".msi", ".dmg", ".pkg", ".zip",
                     ".tgz", ".tar.gz", ".deb", ".pacman", ".7z", ".rar",
                     ".sha256", ".sig")
# Проектные документы (ЦУ 11.12): дорожная карта и КП приходят pdf/docx/xlsx.
# .epub — 14.12 (мандат ЦУ izz-tg-download-epub-1214): заказчица прислала книгу
# в EPUB; epub — это zip-контейнер (application/epub+zip), а .zip уже в списке,
# так что нового класса риска нет: те же проверки имени/пути/лимита.
PROJECT_DOC_EXT = (".pdf", ".docx", ".xlsx", ".csv", ".md", ".txt",
                   ".png", ".jpg", ".jpeg", ".zip", ".epub")
# Каталог проектных материалов и группа, для которой он разрешён (одна пара).
PROJECT_SOURCES = os.path.expanduser(
    os.environ.get("TG_PROJECT_SOURCES", "~/Projects/permapark/data/sources"))
PROJECT_SOURCES_TARGETS = {os.environ.get("TG_PROJECT_SOURCES_TARGET",
                                          "-1005784465098")}


def _forbidden_roots():
    """Запрещённые корни — те же, что в send_file (единый список)."""
    return (
        os.path.expanduser("~/.local/state/tg-auth"),
        os.path.expanduser("~/.secrets"),
        os.path.expanduser("~/.ssh"),
        os.path.expanduser("~/.gnupg"),
        "/proc", "/sys", "/dev", "/run", "/etc",
    )
JOURNAL_MAX_BYTES = 1 * 1024 * 1024   # ротация журнала наблюдений: 1 МБ
JOURNAL_MAX_LINES = 20000       # или 20 000 строк
JOURNAL_KEEP_LINES = 5000       # после ротации оставляем последний хвост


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


def _ensure_hr_state_dir():
    """Каталог состояния профиля hr: 0700, создаётся только при записи.

    OSError пробрасывается: клапан отправок при недоступности состояния
    закрывает отправку (fail-closed), наблюдение journals — лучшие усилия.
    """
    try:
        os.makedirs(HR_STATE_DIR, mode=0o700, exist_ok=True)
        os.chmod(HR_STATE_DIR, 0o700)
    except OSError:  # noqa: BLE001
        raise


def _rotate_jsonl(path):
    """Оставить последние JOURNAL_KEEP_LINES строк атомарно.

    Запись во временный файл + os.replace, права 0600 — без библиотек.
    """
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    if len(lines) <= JOURNAL_KEEP_LINES:
        return
    keep = lines[-JOURNAL_KEEP_LINES:]
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.writelines(keep)
    os.replace(tmp_path, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _append_jsonl(path, records):
    """Append-only журнал: каждая запись — отдельная строка JSON, файл 0600.

    Ротация: при превышении JOURNAL_MAX_BYTES или JOURNAL_MAX_LINES
    оставляем последние JOURNAL_KEEP_LINES строк — атомарно, права 0600.
    Ротация не ложит запись: при ошибке пишем как есть.
    """
    _ensure_hr_state_dir()
    try:
        if os.path.exists(path):
            st = os.stat(path)
            if st.st_size > JOURNAL_MAX_BYTES:
                _rotate_jsonl(path)
            else:
                with open(path, encoding="utf-8") as f:
                    n_lines = sum(1 for _ in f)
                if n_lines > JOURNAL_MAX_LINES:
                    _rotate_jsonl(path)
    except OSError:  # noqa: BLE001 — ротация вспомогательная
        pass
    with open(path, "a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _load_observed():
    """Записи журнала наблюдений; битые/пустые строки пропускаются, без падения."""
    records = []
    try:
        with open(OBSERVED_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:  # noqa: BLE001 — битую строку пропускаем
                    continue
                if isinstance(rec, dict):
                    records.append(rec)
    except FileNotFoundError:
        return records
    except Exception:  # noqa: BLE001 — журнал не роняет брокер
        return records
    return records


def _message_author(msg):
    """Нормализованный адрес автора сообщения: username или id, без имён."""
    s = getattr(msg, "sender", None)
    if s is not None:
        username = getattr(s, "username", "") or ""
        if username:
            return tg_profile.normalize_target("@" + username)
        sid = getattr(s, "id", None)
        if sid is not None:
            return str(sid)
        return ""
    sid = getattr(msg, "sender_id", None)
    return str(sid) if sid is not None else ""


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


def _sent_log(prof, target, op, result, message_id=None,
              delivery="accepted", reason=None):
    """Журнал отправок (ЦУ 03.12): одна строка на отправку, append-only
    с ротацией. Учёт проверяемый: сумма строк = счётчик."""
    row = {"ts": int(time.time()),
           "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "profile": prof.get("name"), "target": target, "op": op,
           "result": result, "message_id": message_id,
           "delivery": delivery}
    if reason:
        row["reason"] = str(reason)[:200]
    try:
        state_dir = _expand(prof["state_dir"])
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        path = os.path.join(state_dir, "sent.jsonl")
        _append_jsonl(path, [row])
    except Exception:  # noqa: BLE001 — журнал не должен ломать отправку
        pass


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


def _send_lock_path():
    """Lock-файл клапана лежит рядом со счётчиком (в тестах — во временном dir)."""
    return os.path.join(os.path.dirname(SEND_COUNTER_PATH), "send.lock")


def _send_counter_path(prof):
    """Счётчик отправок — ПО ПРОФИЛЮ (ЦУ 07.12): раньше нецелевые линии
    писали в общий hr-файл, и любая отправка съедала «hr-квоту»."""
    return os.path.join(_expand(prof["state_dir"]), "send-counter.json")


def _read_send_counter_file(path=None):
    """Прочитать счётчик отправок. OSError и битый JSON пробрасываются."""
    with open(path or SEND_COUNTER_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def _write_send_counter_file(data, path=None):
    """Записать счётчик атомарно (tmp + os.replace, 0600). OSError пробрасывается."""
    _ensure_hr_state_dir()
    target = path or SEND_COUNTER_PATH
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    tmp_path = target + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp_path, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass


def _reserve_send_slot():
    """Зарезервировать слот суточного лимита отправок атомарно до сети.

    Под fcntl.flock на отдельный lock-файл в каталоге состояния: читает
    счётчик, проверяет < SEND_LIMIT_PER_DAY, пишет +1, снимает блокировку.
    При недоступности каталога/счётчика или исчерпанном лимите —
    ValueError: отправка отклоняется до сети (fail-closed).
    """
    try:
        _ensure_hr_state_dir()
    except OSError as exc:
        raise ValueError(
            f"клапан отправок недоступен: каталог состояния недоступен "
            f"({exc}) — отправка отклонена")
    lock_fd = None
    try:
        lock_fd = os.open(_send_lock_path(),
                          os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise ValueError(
            f"клапан отправок недоступен: не открыть блокировку "
            f"({exc}) — отправка отклонена")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            data = _read_send_counter_file()
        except FileNotFoundError:
            data = {}  # счётчика ещё нет — начинаем с нуля
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"клапан отправок недоступен: не прочитать счётчик "
                f"({exc}) — отправка отклонена")
        today = time.strftime("%Y-%m-%d", time.gmtime())
        try:
            value = int(data.get(today, 0))
        except (TypeError, ValueError):
            value = 0
        if value >= SEND_LIMIT_PER_DAY:
            raise ValueError(
                f"суточный лимит {SEND_LIMIT_PER_DAY} отправок исчерпан")
        data[today] = value + 1
        try:
            _write_send_counter_file(data)
        except OSError as exc:
            raise ValueError(
                f"клапан отправок недоступен: не записать счётчик "
                f"({exc}) — отправка отклонена")
        return True
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(lock_fd)


def _release_send_slot():
    """Вернуть слот назад (декремент под той же блокировкой) после неудачи.

    Неуспешная отправка не съедает квоту. Ошибки учёта — лучшие усилия.
    """
    try:
        _ensure_hr_state_dir()
    except OSError:
        return
    lock_fd = None
    try:
        lock_fd = os.open(_send_lock_path(),
                          os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            data = _read_send_counter_file()
        except FileNotFoundError:
            return  # счётчика нет — возвращать нечего
        except (OSError, ValueError):
            return
        today = time.strftime("%Y-%m-%d", time.gmtime())
        try:
            value = int(data.get(today, 0))
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            data[today] = value - 1
            if data[today] <= 0:
                data.pop(today, None)
            try:
                _write_send_counter_file(data)
            except OSError:
                pass
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(lock_fd)


class Broker:
    def __init__(self):
        # Второй экземпляр брокера (второй аккаунт, Р-140): TG_BROKER_PROFILE —
        # основной профиль, TG_BROKER_PROFILES — какие профили обслуживать
        # (по умолчанию — все, поведение единственного брокера не меняется).
        self.primary = os.environ.get("TG_BROKER_PROFILE", "ssa") or "ssa"
        only = [x.strip() for x in os.environ.get("TG_BROKER_PROFILES", "").split(",")
                if x.strip()]
        self.profiles = {}
        for name, prof in tg_profile.PROFILES.items():
            if only and name not in only:
                continue
            env_file = _expand(prof["env_file"])
            try:
                env = tg_profile.load_env(env_file)
            except FileNotFoundError:
                env = {}
            self.profiles[name] = {"def": prof, "env": env}
        penv = (self.profiles.get(self.primary) or {}).get("env") or {}
        base = penv if penv.get("TG_API_ID") else (self.profiles.get("ssa") or {}).get("env", {})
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
        self.last_delivered = {}  # profile -> max доставленный id (health)
        self._health_task = None

    # --- жизненный цикл --------------------------------------------------
    async def start(self):
        from telethon import TelegramClient, events
        session = _expand((self.profiles.get(self.primary) or {}).get("def", {})
                          .get("session") or tg_profile.AUTH_SESSION)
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
                self.last_delivered[name] = max(
                    self.last_delivered.get(name, 0), msg.id)

        self._health_task = asyncio.create_task(self._health_loop())

    # --- health: «connected, но событий нет» ≠ здоровье -------------------
    async def _chat_tail(self, name, min_id=0, limit=1):
        """Последние сообщения чата профиля по id, без read()/топиков:
        live-события топик не фильтрует, health — тоже по всему чату."""
        ent = self.entities.get(name)
        if ent is None:
            return []
        msgs = []
        async for m in self.client.iter_messages(ent, limit=limit,
                                                 min_id=int(min_id)):
            msgs.append(m)
        return sorted(msgs, key=lambda x: x.id)

    async def _health_loop(self):
        while True:
            await asyncio.sleep(HEALTH_INTERVAL)
            try:
                subscribed = {p for p, _ in self.subscribers}
                for name in sorted(subscribed):
                    if name not in self.entities:
                        continue
                    tail = await self._chat_tail(name, limit=1)
                    if not tail:
                        continue
                    newest = tail[-1].id
                    last = self.last_delivered.get(name, 0)
                    if last == 0:
                        # Базовая точка: историю до старта не догоняем
                        # (догон при рестарте — через watch(min_id) сторожа).
                        self.last_delivered[name] = newest
                        continue
                    if newest > last:
                        print(f"tg-broker: HEALTH-WARNING {name}: в чате "
                              f"id={newest}, доставлено до {last} — догон",
                              flush=True)
                        missed = await self._chat_tail(name, min_id=last,
                                                       limit=100)
                        for m in missed:
                            prof = self.profiles[name]["def"]
                            payload = {"event": "message", "profile": name,
                                       "out": bool(getattr(m, "out", False)),
                                       "row": _row(m, prof), "catchup": True}
                            for sub_profile, queue in list(self.subscribers):
                                if sub_profile == name:
                                    queue.put_nowait(payload)
                            self.last_delivered[name] = max(
                                self.last_delivered.get(name, 0), m.id)
            except Exception as exc:  # noqa: BLE001 — цикл не должен умирать
                print(f"tg-broker: health-цикл ошибка {type(exc).__name__}: "
                      f"{exc}", flush=True)

    async def close(self):
        if self._health_task is not None:
            self._health_task.cancel()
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

    def _require_target(self, prof, target, window=None):
        """Для целевого профиля (hr): цель обязательна и разрешена.

        Разрешена цель из белого списка targets.json или адрес, встречавшийся
        в журнале наблюдений не ранее чем `window` секунд назад (если window
        задан). Проверка чисто локальная — без обращения к сети. Возвращает
        нормализованную цель или None для не-целевых профилей.
        """
        if prof.get("targeted"):
            if target in (None, "", "chat"):
                raise ValueError(
                    f"профиль {prof['name']}: цель (target) обязательна "
                    f"(@username или числовой id чата)")
            norm = tg_profile.normalize_target(target)
            allowed = set(tg_profile.load_targets(prof))
            if window is not None:
                allowed |= self._observed_targets(window)
            if norm not in allowed:
                raise ValueError(
                    f"профиль {prof['name']}: цель {target!r} не в белом "
                    f"списке {prof.get('targets_file')} — отказ без сети")
            return norm
        return None

    def _require_read_target(self, prof, target, window=None):
        """Цель для ЧТЕНИЯ (read/download) целевого профиля.

        То же, что `_require_target` (targets.json + observed-окно), плюс
        read-scoped цели `topic_scoped_targets` — они разрешены ТОЛЬКО на
        чтение/выгрузку и в send/send_file не попадают (политика записи не
        расширяется: 22.12, шина рекрутинга — портал только read+download).
        """
        if prof.get("targeted"):
            if target in (None, "", "chat"):
                raise ValueError(
                    f"профиль {prof['name']}: цель (target) обязательна "
                    f"(@username или числовой id чата)")
            norm = tg_profile.normalize_target(target)
            scoped = {str(k) for k in (prof.get("topic_scoped_targets") or {})}
            allowed = set(tg_profile.load_targets(prof)) | scoped
            if window is not None:
                allowed |= self._observed_targets(window)
            if norm not in allowed:
                raise ValueError(
                    f"профиль {prof['name']}: цель {target!r} не в белом "
                    f"списке {prof.get('targets_file')} — отказ без сети")
            return norm
        return None

    def _observed_targets(self, seconds):
        """Адреса из журнала наблюдений, свежее не более `seconds` назад."""
        now = time.time()
        cutoff = now - seconds
        out = set()
        for rec in _load_observed():
            try:
                ts = float(rec.get("ts", 0))
            except (TypeError, ValueError):
                continue
            if cutoff <= ts <= now:  # будущий ts (ручная порча журнала) не проходит окно
                t = rec.get("target")
                if t is not None:
                    out.add(str(t))
        return out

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

    @staticmethod
    def _int_topic(topic):
        try:
            return int(topic)
        except (TypeError, ValueError):
            raise ValueError(f"topic должен быть числом, получено {topic!r}")

    def _check_target_topic(self, prof, target_norm, topic):
        """Топик для targeted-цели (профиль hr, 22.12, шина рекрутинга).

        Если цель объявлена в `topic_scoped_targets` — её можно читать только
        в перечисленных топиках (и без topic такой чат не читается). Иначе —
        как раньше: topic опционален; задан — нормализуем в число.
        """
        scoped = (prof.get("topic_scoped_targets") or {}).get(str(target_norm))
        if scoped is None:
            return None if topic is None else self._int_topic(topic)
        allowed = sorted({int(x) for x in scoped})
        if topic is None:
            raise ValueError(
                f"профиль {prof['name']}: цель {target_norm} читается только в "
                f"топиках {allowed} — укажи topic")
        t = self._int_topic(topic)
        if t not in allowed:
            raise ValueError(
                f"профиль {prof['name']}: чтение {target_norm} только в топиках "
                f"{allowed} — отказ")
        return t

    def _check_topic(self, prof, target, for_send=True):
        if target in (None, "", "chat"):
            if prof.get("chat_scope"):
                return None
            raise ValueError(f"профиль {prof['name']}: нужен явный топик")
        # Чат профиля фиксирован (chat_scope): «target» здесь — только номер
        # топика. Огромное число — это id чата, то есть попытка писать в чужой
        # чат. Отказ ДО сети (мандат ЦУ 11.12: targeted-проверка permapark).
        try:
            as_int = int(target)
        except (TypeError, ValueError):
            raise ValueError(
                f"профиль {prof['name']}: target должен быть номером топика "
                f"(чат фиксирован) — отказ")
        if abs(as_int) > 100_000:
            raise ValueError(
                f"профиль {prof['name']}: {target!r} похоже на id чата, а профиль "
                f"пишет только в свой чат — отказ без сети")
        topic = as_int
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

    @staticmethod
    def _is_address(target):
        """Адрес чата (не топик): @username, t.me-ссылка, название, имя."""
        if target is None:
            return False
        t = str(target).strip()
        if t == "" or t == "chat" or t.lstrip("-").isdigit():
            return False
        return True

    @staticmethod
    def _marked_id(ent):
        """Полный id чата: каналы/супергруппы — с префиксом -100 (как в диалогах)."""
        try:
            bare = int(getattr(ent, "id", 0))
        except (TypeError, ValueError):
            return 0
        if getattr(ent, "broadcast", False) or getattr(ent, "megagroup", False):
            return int(f"-100{bare}")
        return bare

    async def _dialog_ids(self):
        ids = set()
        async for d in self.client.iter_dialogs(limit=500):
            try:
                ids.add(abs(int(d.id)))
            except (TypeError, ValueError):
                continue
        return ids

    async def resolve(self, address):
        """Адрес → {id, title, kind}. Неизвестный — ошибка, без подмены."""
        from telethon.tl.functions.messages import CheckChatInviteRequest
        raw = str(address).strip()
        s = raw[1:] if raw.startswith("@") else raw
        kind = "unknown"
        if "t.me/" in s:
            part = s.split("t.me/", 1)[1].strip("/")
            if part.startswith("joinchat/"):
                part = "+" + part[len("joinchat/"):]
            if part.startswith("+"):
                try:
                    inv = await self.client(CheckChatInviteRequest(part[1:]))
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(
                        f"адрес {raw!r}: приглашение недействительно или истекло "
                        f"({type(exc).__name__})")
                ent = getattr(inv, "chat", None)
                if ent is None:
                    raise ValueError(
                        f"адрес {raw!r}: приглашение не принято — сначала "
                        "вступите в чат этим аккаунтом")
                kind = "invite"
            else:
                ent = await self.client.get_entity(part)
        elif s.startswith("tg://"):
            ent = await self.client.get_entity(s.split("domain=", 1)[-1].split("&", 1)[0])
        elif s.lstrip("-").isdigit():
            ent = await self.client.get_entity(int(s))
        else:
            ent = await self.client.get_entity(s)

        cid = self._marked_id(ent)
        if not cid:
            raise ValueError(f"адрес {raw!r}: не удалось получить id чата")
        if abs(cid) not in await self._dialog_ids():
            raise ValueError(
                f"адрес {raw!r}: аккаунт не состоит в этом чате (нет в диалогах)")
        return {"id": cid,
                "title": getattr(ent, "title", None) or getattr(ent, "first_name", None),
                "kind": kind, "username": getattr(ent, "username", None)}

    async def dialogs(self, limit=200):
        """Диалоги профиля: id + название + тип + форум?"""
        out = []
        async for d in self.client.iter_dialogs(limit=int(limit)):
            ent = d.entity
            out.append({"id": d.id, "title": d.name,
                        "kind": type(ent).__name__ if ent is not None else "unknown",
                        "username": getattr(ent, "username", None),
                        "forum": bool(getattr(ent, "forum", False))})
        return {"ok": True, "count": len(out), "dialogs": out}

    async def topics(self, profile, target=None):
        from telethon.tl.functions.messages import GetForumTopicsRequest
        if target not in (None, "", "chat"):
            if not self._is_address(target) and not str(target).lstrip("-").isdigit():
                raise ValueError(f"topics: {target!r} не адрес чата")
            info = await self.resolve(target)
            ent = await self.client.get_entity(int(info["id"]))
        else:
            ent = self._entity(profile)
        r = await self.client(GetForumTopicsRequest(
            peer=ent, offset_date=None, offset_id=0, offset_topic=0, limit=100))
        detail = [{"id": t.id, "title": getattr(t, "title", None),
                   "closed": bool(getattr(t, "closed", False))} for t in r.topics]
        return {"ok": True, "topics": sorted(t.id for t in r.topics),
                "topics_detail": sorted(detail, key=lambda x: x["id"])}

    async def read(self, profile, target=None, limit=20, min_id=0, topic=None):
        prof = self._prof(profile)
        if prof.get("targeted"):
            # hr-режим: цель — @username или числовой id, обязательна, в белом
            # списке (проверка локальная — без сети); сущность резолвится по
            # сети только после прохождения белого списка.
            target_norm = self._require_read_target(
                prof, target, window=OBSERVED_READ_WINDOW)
            # 22.12: topic для targeted-цели (шина рекрутинга: портал, 332)
            topic_id = self._check_target_topic(prof, target_norm, topic)
            ent = await self._resolve_entity(profile, target_norm)
            msgs = []
            async for m in self.client.iter_messages(
                    ent, limit=int(limit), min_id=int(min_id),
                    **({"reply_to": topic_id} if topic_id is not None else {})):
                msgs.append(m)
            out = []
            for m in sorted(msgs, key=lambda x: x.id):
                row = _row(m, prof)
                out.append({"id": m.id, "topic": topic_id, "date": row["date"],
                            "from": row["from"], "text": m.text or "",
                            "out": bool(getattr(m, "out", False)),
                            "row": row})
            # успешное чтение: фиксируем авторов в журнале наблюдений
            try:
                self._observe(target_norm, msgs)
            except Exception:  # noqa: BLE001 — наблюдение вспомогательное
                pass
            return {"ok": True, "count": len(out), "messages": out}
        # адрес + топик: конкретный топик именно этой группы (а не профиля).
        # Для профиля с фиксированным чатом (chat_scope) target — это НОМЕР
        # ТОПИКА, а не адрес: дефект 14.12 — tg-read кладёт номер топика и в
        # topic, и в target, и ветка resolve(target) падала с «не найдена
        # сущность PeerUser(12)». Адрес = не-цифровой или id чата (>100 000).
        is_addr = target not in (None, "", "chat") and not (
            # порог из _check_topic: номер топика малое число, id чата огромное
            str(target).strip().lstrip("-").isdigit()
            and abs(int(str(target).strip())) <= 100_000
        )
        if topic is not None and is_addr:
            info = await self.resolve(target)
            ent = await self.client.get_entity(int(info["id"]))
            from telethon.tl.functions.messages import GetForumTopicsRequest
            r = await self.client(GetForumTopicsRequest(
                peer=ent, offset_date=None, offset_id=0, offset_topic=0, limit=100))
            known = {t.id for t in r.topics}
            if int(topic) not in known:
                raise ValueError(
                    f"топика {topic} нет в группе {info['title']!r} "
                    f"(есть: {sorted(known)}) — отказ")
            msgs = []
            async for m in self.client.iter_messages(
                    ent, limit=int(limit), min_id=int(min_id), reply_to=int(topic)):
                msgs.append(m)
            out = []
            for m in sorted(msgs, key=lambda x: x.id):
                row = _row(m, prof)
                out.append({"id": m.id, "topic": int(topic), "date": row["date"],
                            "from": row["from"], "text": m.text or "",
                            "out": bool(getattr(m, "out", False)), "row": row})
            return {"ok": True, "count": len(out), "target": info["title"],
                    "messages": out}

        if target not in (None, "", "chat") and not str(target).strip().isdigit():
            info = await self.resolve(target)
            ent = await self.client.get_entity(int(info["id"]))
            return await self._read_chat(ent, prof, limit, min_id, info["title"])
        if str(target).strip().lstrip("-").isdigit():
            maybe = str(target).strip()
            if abs(int(maybe)) in await self._dialog_ids():
                # это id чата, а не топик: читаем именно его
                info = await self.resolve(maybe)
                ent = await self.client.get_entity(int(info["id"]))
                return await self._read_chat(ent, prof, limit, min_id, info["title"])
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

    async def _read_chat(self, ent, prof, limit, min_id, title=None):
        msgs = []
        async for m in self.client.iter_messages(ent, limit=int(limit), min_id=int(min_id)):
            msgs.append(m)
        out = []
        for m in sorted(msgs, key=lambda x: x.id):
            row = _row(m, prof)
            out.append({"id": m.id, "topic": None, "date": row["date"],
                        "from": row["from"], "text": m.text or "",
                        "out": bool(getattr(m, "out", False)), "row": row})
        return {"ok": True, "count": len(out), "target": title, "messages": out}

    async def discussion(self, profile, target, message_id):
        """Сообщение-обсуждение поста канала (для комментариев, 22.12).

        Комментарий в Telegram = send в дискуссионную группу канала с reply_to
        на сообщение обсуждения. Операция находит это сообщение:
        {ok, chat_id, message_id} — chat_id дискуссионной группы, message_id
        для reply_to. Метаданные, без отправки.
        """
        from telethon.tl.functions.messages import GetDiscussionMessageRequest
        if not message_id:
            raise ValueError("discussion: message_id поста обязателен")
        if target in (None, "", "chat"):
            raise ValueError("discussion: target (канал @username|id) обязателен")
        ent = await self._resolve_entity(profile, target)
        res = await self.client(GetDiscussionMessageRequest(
            peer=ent, msg_id=int(message_id)))
        msgs = getattr(res, "messages", None) or []
        if not msgs:
            raise ValueError(
                f"у поста {message_id} нет обсуждения (комментарии выключены?)")
        m = msgs[0]
        pid = getattr(m, "peer_id", None)
        cid_bare = (getattr(pid, "channel_id", None)
                    or getattr(pid, "chat_id", None)) if pid is not None else None
        if not cid_bare:
            raise ValueError("discussion: не удалось определить чат обсуждения")
        return {"ok": True, "chat_id": int(f"-100{cid_bare}"),
                "message_id": int(m.id)}

    async def leave(self, profile, target):
        """Выход из дискуссионной группы (22.12, слово владельца/Смотрителя HR).

        Рамки: только профиль hr; только leave_allow (две внепрофильные группы);
        одна попытка на группу, без ретраев; строка аудита кто/когда/группа/
        результат — в журнал профиля + leave-attempts.json.
        """
        prof = self._prof(profile)
        if prof.get("name") != "hr":
            raise ValueError("leave: разрешён только профиль hr")
        if target in (None, "", "chat"):
            raise ValueError("leave: target (id или @username группы) обязателен")
        norm = tg_profile.normalize_target(target)
        allow = prof.get("leave_allow") or {}
        canon, uname = None, ""
        for gid, gu in allow.items():
            names = {str(gid).strip().lower(),
                     str(gu).strip().lstrip("@").lower()}
            if norm in names:
                canon, uname = str(gid).strip().lower(), str(gu).strip().lstrip("@")
                break
        if canon is None:
            raise ValueError(
                f"leave: {target!r} не в leave_allow профиля hr — отказ без сети")
        attempts_path = os.path.join(_expand(prof["state_dir"]),
                                     "leave-attempts.json")
        attempts = {}
        if os.path.exists(attempts_path):
            try:
                with open(attempts_path, encoding="utf-8") as f:
                    attempts = json.load(f)
            except Exception:
                raise ValueError("leave: leave-attempts.json повреждён — отказ")
            if canon in attempts:
                prev = attempts[canon] or {}
                raise ValueError(
                    f"leave: попытка для {canon} уже была "
                    f"({prev.get('result')}, {prev.get('ts_iso')}) — "
                    "одна попытка на группу")
        from telethon.tl.functions.channels import LeaveChannelRequest
        result, detail = "error", ""
        try:
            ent = None
            try:
                ent = await self.client.get_entity(int(canon))
            except Exception:  # noqa: BLE001 — фолбэк на username ниже
                ent = None
            if ent is not None and self._marked_id(ent) != int(canon):
                ent = None
            if ent is None and uname:
                ent = await self.client.get_entity(str(uname))
                if self._marked_id(ent) != int(canon):
                    raise ValueError(
                        f"leave: @{uname} ведёт не на {canon} — отказ")
            if ent is None:
                raise ValueError(f"leave: не удалось разрешить {canon}")
            await self.client(LeaveChannelRequest(ent))
            result = "ok"
        except Exception as exc:  # noqa: BLE001 — одна попытка, без ретраев
            detail = f"{type(exc).__name__}: {exc}"
        now = time.time()
        ts_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        rec = {"ts": int(now), "ts_iso": ts_iso, "who": "profile:hr",
               "group": canon, "result": result}
        if detail:
            rec["detail"] = detail[:300]
        attempts[canon] = rec
        try:
            os.makedirs(os.path.dirname(attempts_path), mode=0o700, exist_ok=True)
            tmp = attempts_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(attempts, f, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, attempts_path)
        except OSError:
            pass
        tg_profile.journal_append(
            {"action": "leave", "group": canon, "result": result,
             **({"detail": detail[:200]} if detail else {})}, prof)
        if result == "error":
            raise ValueError(f"leave {canon}: отказ/ошибка — {detail[:200]}")
        return {"ok": True, "group": canon, "result": result, "ts": ts_iso}

    async def join(self, profile, target):
        """Вступление в дискуссионную группу (22.12, слово Смотрителя HR).

        Жёсткие рамки: только профиль hr; только три группы из join_allow
        (и они же должны быть в targets.json); одна попытка на группу (без
        ретраев и массовых вступлений); строка аудита кто/когда/группа/
        результат — в журнал профиля + join-attempts.json.
        """
        prof = self._prof(profile)
        if prof.get("name") != "hr":
            raise ValueError("join: разрешён только профиль hr")
        if target in (None, "", "chat"):
            raise ValueError("join: target (id или @username группы) обязателен")
        norm = tg_profile.normalize_target(target)
        allow = prof.get("join_allow") or {}
        canon, uname = None, ""
        for gid, gu in allow.items():
            names = {str(gid).strip().lower(),
                     str(gu).strip().lstrip("@").lower()}
            if norm in names:
                canon, uname = str(gid).strip().lower(), str(gu).strip().lstrip("@")
                break
        if canon is None:
            raise ValueError(
                f"join: {target!r} не в join_allow профиля hr — отказ без сети")
        wl = {tg_profile.normalize_target(x) for x in tg_profile.load_targets(prof)}
        if canon not in wl:
            raise ValueError(
                f"join: {canon} не в whitelist targets.json — отказ без сети")
        attempts_path = os.path.join(_expand(prof["state_dir"]),
                                     "join-attempts.json")
        attempts = {}
        if os.path.exists(attempts_path):
            try:
                with open(attempts_path, encoding="utf-8") as f:
                    attempts = json.load(f)
            except Exception:
                raise ValueError("join: join-attempts.json повреждён — отказ")
            if canon in attempts:
                prev = attempts[canon] or {}
                raise ValueError(
                    f"join: попытка для {canon} уже была "
                    f"({prev.get('result')}, {prev.get('ts_iso')}) — "
                    "одна попытка на группу")
        from telethon.errors import UserAlreadyParticipantError
        from telethon.tl.functions.channels import JoinChannelRequest
        result, detail = "error", ""
        try:
            # канон — id дискуссионной группы (join_allow); резолвим именно её.
            # @username в join_allow — это username КАНАЛА (не группы!): как
            # резолв-фолбэк допустим только если marked id совпал с canon
            # (дефект 22.12: username вёл в канал @msk_rabota, не в дискуссию).
            ent = None
            try:
                ent = await self.client.get_entity(int(canon))
            except Exception:  # noqa: BLE001 — фолбэк на username ниже
                ent = None
            if ent is not None and self._marked_id(ent) != int(canon):
                ent = None
            if ent is None and uname:
                ent = await self.client.get_entity(str(uname))
                if self._marked_id(ent) != int(canon):
                    raise ValueError(
                        f"join: @{uname} ведёт не на {canon} — отказ")
            if ent is None:
                raise ValueError(f"join: не удалось разрешить {canon}")
            await self.client(JoinChannelRequest(ent))
            result = "ok"
        except UserAlreadyParticipantError:
            result = "already"
        except Exception as exc:  # noqa: BLE001 — одна попытка, без ретраев
            detail = f"{type(exc).__name__}: {exc}"
        now = time.time()
        ts_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        rec = {"ts": int(now), "ts_iso": ts_iso, "who": "profile:hr",
               "group": canon, "result": result}
        if detail:
            rec["detail"] = detail[:300]
        attempts[canon] = rec
        try:
            os.makedirs(os.path.dirname(attempts_path), mode=0o700, exist_ok=True)
            tmp = attempts_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(attempts, f, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, attempts_path)
        except OSError:
            pass
        tg_profile.journal_append(
            {"action": "join", "group": canon, "result": result,
             **({"detail": detail[:200]} if detail else {})}, prof)
        if result == "error":
            raise ValueError(f"join {canon}: отказ/ошибка — {detail[:200]}")
        return {"ok": True, "group": canon, "result": result, "ts": ts_iso}

    async def download(self, profile, target, message_id):
        """Скачать медиа сообщения по явному запросу (спека
        docs/specs/tg-broker-download.md): белый список image/*+pdf,
        лимит 20 МБ, имя из id+расширения по mime (не из file.name),
        атомарно .part+replace, 0700/0600, ошибки внятные."""
        prof = self._prof(profile)
        target_norm = None
        if prof.get("targeted"):
            target_norm = self._require_read_target(
                prof, target, window=OBSERVED_READ_WINDOW)
            ent = await self._resolve_entity(profile, target_norm)
            target_part = str(target_norm)
        else:
            self._check_topic(prof, target, for_send=False)
            # target передан — читаем ИЗ ЭТОГО чата, как read (ЦУ 11.12):
            # иначе скачивание шло из чата профиля, куда target не относится.
            if target not in (None, "", "chat"):
                try:
                    info = await self.resolve(str(target))
                    ent = await self.client.get_entity(int(info["id"]))
                except Exception:  # noqa: BLE001 — цель не разрешилась: чат профиля
                    ent = self._entity(profile)
            else:
                ent = self._entity(profile)
            target_part = str(target)
        if not message_id:
            raise ValueError("message_id не передан")
        msg = await self.client.get_messages(ent, ids=int(message_id))
        if msg is None:
            raise ValueError(f"сообщение {message_id} не найдено")
        if prof.get("targeted"):
            # scoped-цель (шина: портал → только топик 332): сообщение обязано
            # принадлежать разрешённому топику (проверка до скачивания)
            scoped = (prof.get("topic_scoped_targets") or {}).get(str(target_norm))
            if scoped is not None:
                allowed = sorted({int(x) for x in scoped})
                mt = _topic_of(msg)
                if mt is None or int(mt) not in allowed:
                    raise ValueError(
                        f"профиль {prof['name']}: сообщение {message_id} вне "
                        f"разрешённых топиков {allowed} — отказ")
        doc = getattr(msg, "document", None)
        photo = getattr(msg, "photo", None)
        if doc is None and photo is None:
            raise ValueError(f"в сообщении {message_id} нет медиа")
        if doc is not None:
            mime = getattr(doc, "mime_type", "") or ""
            known_size = getattr(doc, "size", 0) or 0
        else:
            mime = "image/jpeg"
            known_size = 0
        doc_ext = ""
        for attr in (getattr(doc, "attributes", None) or []) if doc is not None else []:
            fname = getattr(attr, "file_name", None)
            if fname:
                doc_ext = os.path.splitext(str(fname))[1].lower()
                break
        # 22.12: расширение mime-белого списка — только для профиля с
        # download_extra_mime и только для scoped-цели (hr: портал/шина → mp4).
        # video/* и audio/* пропускаются ТОЛЬКО через extra_mime (иначе файл
        # video/mp4 с именем .png проходил по doc_ext — дыра белого списка).
        extra_mime = tuple(prof.get("download_extra_mime") or ())
        extra_ok = bool(extra_mime) and (
            not prof.get("targeted")
            or str(target_norm) in (prof.get("topic_scoped_targets") or {}))
        if mime.startswith("video/") or mime.startswith("audio/"):
            mime_allowed = extra_ok and mime in extra_mime
        else:
            mime_allowed = (mime.startswith("image/")
                            or mime == "application/pdf"
                            or doc_ext in PROJECT_DOC_EXT
                            or (extra_ok and mime in extra_mime))
        if not mime_allowed:
            raise ValueError(
                f"тип {mime or 'unknown'} вне белого списка "
                "(image/*, application/pdf, pdf/docx/xlsx/csv/md/txt/png/jpg/zip/epub"
                + (f", {prof['name']}:{list(extra_mime)}" if extra_ok else "")
                + ") — отказ")
        if known_size and known_size > DOWNLOAD_MAX_BYTES:
            raise ValueError(
                f"файл {known_size} байт больше лимита "
                f"{DOWNLOAD_MAX_BYTES} — отказ до скачивания")
        ext = mimetypes.guess_extension(mime) or (
            ".jpg" if mime.startswith("image/") else ".bin")
        safe_target = "".join(
            c if (c.isalnum() or c in "@_.-") else "_" for c in target_part)
        root = os.path.join(_expand(prof["state_dir"]), "files")
        out_dir = os.path.join(root, safe_target)
        final = os.path.join(out_dir, f"{int(message_id)}{ext}")
        # Путь — только внутри корня профиля; никаких symlink на цели.
        real_root = os.path.realpath(root)
        if os.path.realpath(out_dir) != os.path.join(real_root, safe_target):
            raise ValueError("путь назначения вне корня профиля — отказ")
        if os.path.islink(final):
            raise ValueError(f"цель — symlink: {final!r} — отказ")
        for forbidden in _forbidden_roots():
            if final == forbidden or final.startswith(forbidden + os.sep):
                raise ValueError(f"путь в запрещённом корне {forbidden}")
        os.makedirs(out_dir, mode=0o700, exist_ok=True)
        os.chmod(out_dir, 0o700)
        tmp = final + ".part"
        try:
            await self.client.download_media(msg, file=tmp)
        except Exception as exc:  # noqa: BLE001
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise ValueError(
                f"скачивание {message_id} не удалось "
                f"({type(exc).__name__}) — частичный файл удалён")
        if not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise ValueError(
                f"скачивание {message_id} вернуло пустой файл — удалён")
        size = os.path.getsize(tmp)
        if size > DOWNLOAD_MAX_BYTES:
            os.unlink(tmp)
            raise ValueError(
                f"скачанный файл {size} байт больше лимита — удалён")
        os.chmod(tmp, 0o600)
        os.replace(tmp, final)
        h = hashlib.sha256()
        with open(final, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return {"ok": True, "path": final, "mime": mime, "size": size,
                "sha256": h.hexdigest(), "id": int(message_id)}

    async def download_to(self, profile, target, message_id, dest=None,
                          filename=None):
        """Скачать файл сообщения НА ХОСТ (без сокета), вернуть путь+размер+sha256.

        Безопасность: только внутри HOST_DOWNLOAD_ROOT, белый список расширений,
        имя нормализуется, симлинки и выход за каталог — отказ, размер в журнал.
        """
        if not message_id:
            raise ValueError("download_to: message_id обязателен")
        root = os.path.realpath(HOST_DOWNLOAD_ROOT)
        os.makedirs(root, mode=0o700, exist_ok=True)
        # Каталог назначения проверяем ДО сети: отказ не должен требовать
        # похода к Telegram (и проверяется без реального message_id).
        target_dir = os.path.realpath(os.path.expanduser(dest)) if dest else root
        allowed_dirs = [root]
        if str(target) in PROJECT_SOURCES_TARGETS:
            allowed_dirs.append(os.path.realpath(os.path.expanduser(PROJECT_SOURCES)))
        if not any(target_dir == d or target_dir.startswith(d + os.sep)
                   for d in allowed_dirs):
            raise ValueError(
                f"каталог назначения {target_dir!r} вне разрешённых "
                f"{allowed_dirs} — отказ")
        ent = None
        if target not in (None, "", "chat"):
            if self._is_address(target) or str(target).lstrip("-").isdigit():
                info = await self.resolve(target)
                ent = await self.client.get_entity(int(info["id"]))
        if ent is None:
            prof = self._prof(profile)
            ent = self._entity(profile)
        msg = await self.client.get_messages(ent, ids=int(message_id))
        if msg is None:
            raise ValueError(f"сообщение {message_id} не найдено")
        doc = getattr(msg, "document", None)
        if doc is None:
            raise ValueError(f"в сообщении {message_id} нет файла")

        orig = None
        for attr in (getattr(doc, "attributes", None) or []):
            name = getattr(attr, "file_name", None)
            if name:
                orig = name
                break
        guess = filename or orig or f"file-{int(message_id)}"
        safe = "".join(c if (c.isalnum() or c in "._-") else "_" for c in str(guess))
        safe = safe.lstrip(".")[:150] or f"file-{int(message_id)}"
        low = safe.lower()
        exts = HOST_DOWNLOAD_EXT
        if str(target) in PROJECT_SOURCES_TARGETS:
            exts = HOST_DOWNLOAD_EXT + PROJECT_DOC_EXT
        if not any(low.endswith(ext) for ext in exts):
            raise ValueError(
                f"расширение {safe!r} вне белого списка {exts} — отказ")

        size_known = int(getattr(doc, "size", 0) or 0)
        if size_known and size_known > HOST_DOWNLOAD_MAX_BYTES:
            raise ValueError(
                f"файл {size_known} байт больше лимита "
                f"{HOST_DOWNLOAD_MAX_BYTES} — отказ")

        os.makedirs(target_dir, mode=0o700, exist_ok=True)
        final = os.path.join(target_dir, safe)
        # Проверка против САМОГО каталога назначения и разрешённых корней, а не
        # только против root: проектный каталог вне root, и проверка «против root»
        # давала отказ всегда (ЦУ 11.12).
        real_final = os.path.realpath(final)
        if not any(real_final.startswith(d + os.sep) for d in allowed_dirs):
            raise ValueError("путь файла выходит за разрешённые каталоги — отказ")
        if os.path.islink(final) or os.path.lexists(final):
            raise ValueError(f"файл {final!r} уже существует — отказ (не перезаписываю)")

        tmp = final + ".part"
        if os.path.lexists(tmp):
            raise ValueError(f"незавершённая загрузка {tmp!r} уже есть — отказ")
        path = await self.client.download_media(msg, file=tmp)
        if not path or not os.path.exists(tmp):
            raise ValueError(f"скачивание {message_id} не создало файл")
        size = os.path.getsize(tmp)
        if not size:
            os.unlink(tmp)
            raise ValueError("скачанный файл пуст — удалён")
        if size > HOST_DOWNLOAD_MAX_BYTES:
            os.unlink(tmp)
            raise ValueError(f"скачанный файл {size} больше лимита — удалён")
        os.chmod(tmp, 0o600)
        os.replace(tmp, final)
        h = hashlib.sha256()
        with open(final, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        digest = h.hexdigest()
        try:
            prof = self._prof(profile)
            _sent_log(prof, str(getattr(ent, "id", "")), "download_to", "ok",
                      message_id=int(message_id),
                      reason=f"size={size} sha256={digest} path={final}")
        except Exception:  # noqa: BLE001 — журнал не ломает скачивание
            pass
        return {"ok": True, "path": final, "size": size, "sha256": digest,
                "name": safe}

    async def send(self, profile, target, text, entities=None, reply_to=None,
                   reply_inbound=None):
        prof = self._prof(profile)
        # 03.12: технических блокировок нет (слово владельца — ограничение
        # номинальное). reply_inbound остаётся полезностью: ответ тредом.
        if reply_to is None and reply_inbound:
            reply_to = int(reply_inbound)
        if prof.get("targeted"):
            return await self._send_targeted(
                prof, profile, target, text, entities, reply_to)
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
        self._inc_send_counter(prof)  # считаем только успешные отправки
        _sent_log(prof, topic, "send", "ok", getattr(sent, "id", None),
                  "accepted")
        return {"ok": True, "id": sent.id,
                "topic": topic, "target": target if prof.get("targeted") else None}

    async def _send_targeted(self, prof, profile, target, text, entities,
                             reply_to):
        """send для целевого профиля hr: слот клапана резервируется до сети."""
        if not (text or "").strip():
            raise ValueError("пустой текст — нечего отправлять")
        target_norm = self._require_target(
            prof, target, window=OBSERVED_SEND_WINDOW)
        _reserve_send_slot()  # слот занят (+1) до любого обращения в сеть
        try:
            ent = await self._resolve_entity(profile, target_norm)
            objs = _entities_from_dicts(entities)
            sent = await self.client.send_message(ent, text, reply_to=reply_to,
                                                  parse_mode=None,
                                                  formatting_entities=objs)
        except Exception as exc:
            _sent_log(prof, target_norm, "send", "refused", None,
                      "failed", type(exc).__name__)
            _release_send_slot()  # неудача возвращает слот в квоту
            raise
        _sent_log(prof, target_norm, "send", "ok", getattr(sent, "id", None),
                  "accepted")
        return {"ok": True, "id": sent.id, "topic": None,
                "target": target if prof.get("targeted") else None}

    async def send_dm(self, profile, target, text, entities=None):
        """Личное сообщение — только из белого списка профиля (dm_allow).

        Заявка рабочей группы 12.12: ссылку с токеном нельзя класть в группу,
        а брокер умел только топики. Гейт до сети: цель вне списка — отказ.
        """
        prof = self._prof(profile)
        allow = {str(a).lower().lstrip("@") for a in (prof.get("dm_allow") or [])}
        if not allow:
            raise ValueError(f"профиль {prof['name']}: личные сообщения не разрешены")
        who = str(target or "").strip().lstrip("@")
        if not who:
            raise ValueError("target обязателен (@username из белого списка)")
        if who.lower() not in allow:
            raise ValueError(
                f"профиль {prof['name']}: личные сообщения только {sorted(allow)} — "
                f"отказ без сети")
        if not (text or "").strip():
            raise ValueError("пустой текст — нечего отправлять")
        try:
            ent = await self.client.get_entity(who)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"не удалось разрешить адресата {who!r}: "
                             f"{type(exc).__name__}: {exc}")
        objs = _entities_from_dicts(entities)
        sent = await self.client.send_message(ent, text, parse_mode=None,
                                              formatting_entities=objs)
        _sent_log(prof, who, "send_dm", "ok", getattr(sent, "id", None), "accepted")
        self._inc_send_counter(prof)
        return {"ok": True, "id": sent.id, "dm": True, "target": who}

    async def send_file(self, profile, target, path, caption=None):
        prof = self._prof(profile)
        if prof.get("targeted"):
            return await self._send_file_targeted(
                prof, profile, target, path, caption)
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
        self._inc_send_counter(prof)  # считаем только успешные отправки
        _sent_log(prof, topic, "send_file", "ok", getattr(sent, "id", None),
                  "accepted")
        return {"ok": True, "id": getattr(sent, "id", None),
                "file": name, "size": size,
                "topic": topic, "target": target if prof.get("targeted") else None}

    async def _send_file_targeted(self, prof, profile, target, path, caption):
        """send_file для целевого профиля hr: слот клапана резервируется до сети."""
        target_norm = self._require_target(
            prof, target, window=OBSERVED_SEND_WINDOW)
        _reserve_send_slot()  # слот занят (+1) до работы с файлом и сетью
        try:
            ent = await self._resolve_entity(profile, target_norm)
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
        except Exception as exc:
            _sent_log(prof, target_norm, "send_file", "refused", None,
                      "failed", type(exc).__name__)
            _release_send_slot()  # любая неудача — слот назад в квоту
            raise
        _sent_log(prof, target_norm, "send_file", "ok",
                  getattr(sent, "id", None), "accepted")
        return {"ok": True, "id": getattr(sent, "id", None),
                "file": name, "size": size, "topic": None,
                "target": target if prof.get("targeted") else None}

    async def chat_info(self, profile, target):
        """Информация о чате: только для целей из белого списка профиля hr.

        Наблюдаемые адреса и личные диалоги не допускаются; отказ срабатывает
        до сети, резолв сущности — только после проверки белого списка.
        """
        prof = self._prof(profile)
        if not prof.get("targeted"):
            raise ValueError("chat_info доступен только для профиля hr")
        norm = self._require_target(prof, target)  # белый список, без окна
        ent = await self._resolve_entity(profile, norm)
        participants = None
        try:
            participants = len(await self.client.get_participants(ent))
        except Exception:  # noqa: BLE001 — список участников опционален
            participants = None
        return {
            "ok": True,
            "id": ent.id,
            "title": getattr(ent, "title", None)
                     or getattr(ent, "username", None)
                     or "",
            "kind": self._kind_of(ent),
            "participants": participants,
        }

    @staticmethod
    def _kind_of(ent):
        try:
            from telethon.tl.types import Channel, Chat, User  # noqa: WPS433
        except Exception:  # noqa: BLE001 — телебот недоступен
            return "channel" if getattr(ent, "title", None) else "user"
        if isinstance(ent, User):
            return "user"
        if isinstance(ent, Channel):
            return "channel"
        if isinstance(ent, Chat):
            return "chat"
        return "channel" if getattr(ent, "title", None) else "user"

    def _observe(self, source, messages):
        """Записать авторов полученных сообщений в observed.jsonl.

        Только нормализованный адрес — без текста сообщений и имён.
        Лучшие усилия: ошибка журнала не ломает чтение.
        """
        now = int(time.time())
        records = []
        for m in messages:
            author = _message_author(m)
            if author:
                records.append({
                    "ts": now,
                    "target": author,
                    "source": source,
                    "kind": "message",
                })
        if not records:
            return
        try:
            _append_jsonl(OBSERVED_PATH, records)
        except Exception:  # noqa: BLE001 — наблюдение вспомогательное
            pass

    def _today_utc(self):
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _inc_send_counter(self, prof):
        """Увеличить счётчик отправок ПРОФИЛЯ — только после успешной
        отправки. Нецелевые линии пишут в свой файл (ЦУ 07.12); ошибки
        учёта глотаются."""
        try:
            path = _send_counter_path(prof)
            try:
                data = _read_send_counter_file(path)
            except FileNotFoundError:
                data = {}
            today = self._today_utc()
            data[today] = int(data.get(today, 0)) + 1
            _write_send_counter_file(data, path)
        except Exception:  # noqa: BLE001 — счётчик вспомогательный
            pass

    async def watch(self, reader, writer, profile, target, min_id=0):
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
        catchup_max = 0
        # Дефект 18.12 (EMFILE, Errno 24): клиент, закрывший сокет (сторож с
        # timeout=5 пересоздаёт watch каждые 5 с), не давал серверу выйти из
        # queue.get() — asyncio-поток на EOF сам сокет не закрывает, handler
        # висел вечно, fd капали до 1024. Читаем peer: EOF → eof_task готов.
        async def _drain_peer():
            try:
                while await reader.read(1024):
                    pass
            except Exception:  # noqa: BLE001
                pass

        eof_task = asyncio.create_task(_drain_peer())
        try:
            # Догон пропущенного (инцидент 02.12: обрыв потока/рестарт давали
            # тишину без ошибки — live-очередь сама gap не заполняет).
            # Backlog идёт ДО live-цикла; live-дубли с id <= catchup_max
            # отбрасываются ниже.
            if int(min_id or 0) > 0:
                try:
                    backlog = await self.read(profile, target, limit=100,
                                              min_id=int(min_id))
                    for m in backlog.get("messages", []):
                        mid = (m.get("row") or {}).get("id")
                        if isinstance(mid, int):
                            catchup_max = max(catchup_max, mid)
                        item = {"event": "message", "profile": profile,
                                "out": bool(m.get("out")),
                                "row": m["row"], "catchup": True}
                        writer.write((json.dumps(item, ensure_ascii=False)
                                      + "\n").encode())
                    await writer.drain()
                except Exception as exc:  # noqa: BLE001
                    # Догон не роняет watch: live продолжается, остаток
                    # доберёт health-цикл; ошибка видна сторожу явно.
                    writer.write((json.dumps(
                        {"event": "catchup_error", "profile": profile,
                         "error": repr(exc)}, ensure_ascii=False)
                        + "\n").encode())
                    await writer.drain()
            while not eof_task.done():
                get_task = asyncio.create_task(queue.get())
                await asyncio.wait({get_task, eof_task},
                                   return_when=asyncio.FIRST_COMPLETED)
                if eof_task.done():
                    get_task.cancel()
                    break
                item = get_task.result()
                if catchup_max:
                    mid = (item.get("row") or {}).get("id")
                    if isinstance(mid, int) and mid <= catchup_max:
                        continue  # live-дубль уже доставленного backlog
                writer.write((json.dumps(item, ensure_ascii=False) + "\n").encode())
                await writer.drain()
        finally:
            if not eof_task.done():
                eof_task.cancel()
            try:
                self.subscribers.remove((profile, queue))
            except ValueError:
                pass

    async def topic_create(self, profile, title):
        """Создать форум-топик в чате профиля (мандат ЦУ 11.12).

        topic_create есть только у chat_scope-профиля: чат фиксирован, тема —
        параметр. Нехватка прав админа — честная ошибка, не «успех».
        """
        prof = self._prof(profile)
        if not prof.get("chat_scope"):
            raise ValueError(f"профиль {prof['name']}: чат не фиксирован — "
                             f"создание топика не поддержано")
        title = (title or "").strip()
        if not title:
            raise ValueError("title обязателен")
        ent = self._entity(profile)
        from telethon.tl.functions.messages import (CreateForumTopicRequest,
                                                    GetForumTopicsRequest)
        import random
        await self.client(CreateForumTopicRequest(
            peer=ent, title=title, random_id=random.getrandbits(63)))
        # id берём из реестра топиков: ответ Updates разбирать хрупко
        res = await self.client(GetForumTopicsRequest(
            peer=ent, offset_date=None, offset_id=0, offset_topic=0, limit=100))
        found = [t for t in (res.topics or []) if getattr(t, "title", "") == title]
        if not found:
            raise ValueError("топик создан, но не найден в реестре — проверь вручную")
        topic = max(found, key=lambda t: t.id)
        _sent_log(prof, topic.id, "topic_create", "ok", None, "accepted")
        return {"ok": True, "id": topic.id, "title": title}

    async def topic_rename(self, profile, topic_id, title):
        """Переименовать форум-топик чата профиля."""
        prof = self._prof(profile)
        if not prof.get("chat_scope"):
            raise ValueError(f"профиль {prof['name']}: чат не фиксирован")
        title = (title or "").strip()
        if not title:
            raise ValueError("title обязателен")
        topic_id = int(topic_id)
        ent = self._entity(profile)
        from telethon.tl.functions.messages import EditForumTopicRequest
        await self.client(EditForumTopicRequest(
            peer=ent, topic_id=topic_id, title=title))
        _sent_log(prof, topic_id, "topic_rename", "ok", None, "accepted")
        return {"ok": True, "id": topic_id, "title": title}

    async def topic_set_closed(self, profile, topic_id, closed):
        """Закрыть/открыть форум-топик чата профиля (заявка ЦУ 11.12).

        Удаления топика в telethon 1.45 нет; «слишком много топиков» чиним
        видимостью — closed=True. Состояние видно в topics (closed: true).
        """
        prof = self._prof(profile)
        if not prof.get("chat_scope"):
            raise ValueError(f"профиль {prof['name']}: чат не фиксирован")
        try:
            topic_id = int(topic_id)
        except (TypeError, ValueError):
            raise ValueError("topic обязателен (номер топика)")
        # тот же гейт, что у send: чат фиксирован, огромное число = чужой чат
        if abs(topic_id) > 100_000:
            raise ValueError(
                f"профиль {prof['name']}: {topic_id} похоже на id чата — отказ без сети")
        ent = self._entity(profile)
        from telethon.tl.functions.messages import EditForumTopicRequest
        await self.client(EditForumTopicRequest(
            peer=ent, topic_id=topic_id, closed=bool(closed)))
        _sent_log(prof, topic_id, "topic_close" if closed else "topic_open",
                  "ok", None, "accepted")
        return {"ok": True, "id": topic_id, "closed": bool(closed)}

    async def handle(self, reader, writer):
        try:
            line = await reader.readline()
            if not line:
                return
            req = json.loads(line.decode() or "{}")
            op = req.get("op")
            profile = req.get("profile") or "ssa"
            ALLOWED = {
                "ping": {"op", "profile"},
                "whoami": {"op", "profile"},
                "admins": {"op", "profile", "chat", "target", "address"},
                "topics": {"op", "profile", "target", "chat", "address"},
                "read": {"op", "profile", "target", "topic", "chat", "address",
                         "limit", "min_id"},
                "send": {"op", "profile", "target", "chat", "address", "text",
                         "entities", "reply_to", "reply_inbound"},
                "send_dm": {"op", "profile", "target", "text", "entities"},
                "send_file": {"op", "profile", "target", "chat", "address",
                              "path", "caption"},
                "chat_info": {"op", "profile", "target", "chat", "address"},
                "download": {"op", "profile", "target", "chat", "address",
                             "message_id", "id"},
                "discussion": {"op", "profile", "target", "chat", "address",
                               "message_id", "id"},
                "join": {"op", "profile", "target", "chat", "address"},
                "leave": {"op", "profile", "target", "chat", "address"},
                "download_to": {"op", "profile", "target", "chat", "address",
                                "message_id", "id", "dest", "filename"},
                "watch": {"op", "profile", "target", "chat", "address", "min_id"},
                "resolve": {"op", "profile", "address", "chat", "target"},
                "dialogs": {"op", "profile", "limit"},
                "topic_create": {"op", "profile", "title"},
                "topic_rename": {"op", "profile", "topic", "title"},
                "topic_close": {"op", "profile", "topic"},
                "topic_open": {"op", "profile", "topic"},
            }
            unknown = sorted(set(req) - ALLOWED.get(op, {"op"}))
            if unknown:
                res = {"ok": False, "error":
                       f"неизвестные параметры {unknown} для {op!r} — отказ "
                       "(подстановки чата профиля не будет)"}
                writer.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await writer.drain()
                return
            # target/chat/address — один смысл: чат; topic — топик профиля
            target = req.get("address") or req.get("chat") or req.get("target")
            pdef = (self.profiles.get(profile) or {}).get("def") or {}
            if pdef.get("read_only") and op in (
                    "send", "send_file", "send_dm", "topic_create", "topic_close",
                    "topic_open", "topic_rename", "join", "leave"):
                res = {"ok": False, "error":
                       f"профиль {profile}: read_only (Р-140) — {op} запрещён"}
                writer.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await writer.drain()
                return
            if op == "ping":
                res = {"ok": True, "channels": sorted(self.entities)}
            elif op == "whoami":
                res = await self.whoami()
            elif op == "admins":
                res = await self.admins(profile, target)
            elif op == "topics":
                res = await self.topics(profile, target)
            elif op == "resolve":
                res = {"ok": True, **(await self.resolve(req.get("address") or target))}
            elif op == "topic_create":
                res = await self.topic_create(profile, req.get("title"))
            elif op == "topic_close":
                res = await self.topic_set_closed(profile, req.get("topic"), True)
            elif op == "topic_open":
                res = await self.topic_set_closed(profile, req.get("topic"), False)
            elif op == "topic_rename":
                res = await self.topic_rename(profile, req.get("topic"),
                                              req.get("title"))
            elif op == "dialogs":
                res = await self.dialogs(req.get("limit", 200))
            elif op == "read":
                res = await self.read(profile, target,
                                      req.get("limit", 20), req.get("min_id", 0),
                                      topic=req.get("topic"))
            elif op == "send":
                res = await self.send(profile, target,
                                      req.get("text", ""),
                                      req.get("entities"),
                                      req.get("reply_to"),
                                      req.get("reply_inbound"))
            elif op == "send_dm":
                res = await self.send_dm(profile, target, req.get("text", ""),
                                         req.get("entities"))
            elif op == "send_file":
                res = await self.send_file(profile, target,
                                           req.get("path", ""),
                                           req.get("caption"))
            elif op == "chat_info":
                res = await self.chat_info(profile, target)
            elif op == "download_to":
                res = await self.download_to(
                    profile, target, req.get("message_id") or req.get("id"),
                    req.get("dest"), req.get("filename"))
            elif op == "discussion":
                res = await self.discussion(
                    profile, target,
                    req.get("message_id") or req.get("id"))
            elif op == "join":
                res = await self.join(profile, target)
            elif op == "leave":
                res = await self.leave(profile, target)
            elif op == "download":
                res = await self.download(
                    profile, target,
                    req.get("message_id") or req.get("id"))
            elif op == "watch":
                await self.watch(reader, writer, profile, target,
                                 req.get("min_id", 0))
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
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass


async def amain():
    broker = Broker()
    # Замок — на сессию ОСНОВНОГО профиля этого экземпляра (второй аккаунт —
    # свой замок на owner.session, канон 02.12: ключ открывает один процесс).
    primary_session = _expand((broker.profiles.get(broker.primary) or {}).get("def", {})
                              .get("session") or tg_profile.AUTH_SESSION)
    lock_path = tg_profile._key_lock_path(primary_session)
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("tg-broker: ключ уже занят другим процессом (сторож или вход) — "
                 "второй потребитель запрещён, это и убивает вход")

    await broker.start()
    sock = _expand(os.environ.get("TG_BROKER_SOCKET", tg_profile.BROKER_SOCKET))
    if os.path.exists(sock):
        os.unlink(sock)
    os.makedirs(os.path.dirname(sock), exist_ok=True)
    server = await asyncio.start_unix_server(broker.handle, path=sock)
    os.chmod(sock, 0o600)

    async def client_supervised() -> None:
        """Клиент под супервизором: обрыв MTProto не гасит брокер.

        Дефект 17.12 (заявка Рабочей группы): run_until_disconnected() при
        дисконнекте возвращался → gather завершал и serve_forever, и процесс —
        systemd рестартил (NRestarts=19+), в окно рестарта сокет отдавал
        ConnectionReset, а клиенты уходили в прямой Telethon и получали
        «ключ занят». Теперь переподключаемся с backoff, канал живет.
        """
        delay = 2
        while True:
            try:
                await broker.client.run_until_disconnected()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — не роняем сервер
                sys.stderr.write(f"tg-broker: клиент отвалился: {e!r}; "
                                 f"реконнект через {delay} с\n")
                sys.stderr.flush()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
            try:
                if not broker.client.is_connected():
                    await broker.client.connect()
            except Exception as e:  # noqa: BLE001 — повторим на следующем витке
                sys.stderr.write(f"tg-broker: reconnect: {e!r}\n")
                sys.stderr.flush()

    print(f"tg-broker: сокет {sock} — единственный канал к сессии", flush=True)
    try:
        async with server:
            await asyncio.gather(server.serve_forever(),
                                 client_supervised())
    finally:
        await broker.close()
        os.close(lock_fd)


if __name__ == "__main__":
    asyncio.run(amain())
