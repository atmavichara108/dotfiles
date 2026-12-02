#!/usr/bin/env python3
"""tg-broker — единственный владелец ключа авторизации (один вход на аккаунт).

Зачем: ключ Telegram умирает навсегда (AuthKeyDuplicated), если им пользуются
два потребителя одновременно из разных точек выхода. До 02.12.2026 каждый
канал держал свою копию ключа ("-guard.session", созданную копированием), и
любая пара «сторож + чтение» могла убить вход.

Правило теперь: файл `~/.local/state/tg-auth/account.session` открывает ТОЛЬКО
этот процесс, под эксклюзивной блокировкой. Все остальные (чтение, отправка,
сторожа) ходят к нему через локальный сокет и никогда не трогают сессию сами.

Протокол: одна строка JSON на запрос, ответ — строка JSON.
  {"op":"whoami"}
  {"op":"read","target":"chat"|33,"limit":20,"min_id":0}
  {"op":"send","target":"chat"|33,"text":"..."}
  {"op":"watch","target":"chat"|33}      — поток событий, соединение не рвётся
"""
import asyncio
import fcntl
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402


def _expand(p):
    return os.path.expanduser(p)


class Broker:
    def __init__(self):
        self.profile = tg_profile.profile()
        self.env_file, _, _ = tg_profile.paths(self.profile)
        self.env = tg_profile.load_env(self.env_file)
        self.entity = None
        self.client = None
        self.subscribers = []  # список asyncio.Queue

    async def start(self):
        from telethon import TelegramClient, events
        api_id = self.env.get("TG_API_ID")
        api_hash = self.env.get("TG_API_HASH")
        if not api_id or not api_hash:
            sys.exit("tg-broker: нет TG_API_ID/TG_API_HASH в " + self.env_file)
        session = _expand(tg_profile.AUTH_SESSION)
        if not os.path.exists(session):
            sys.exit(f"tg-broker: нет файла авторизации {session} — сначала вход "
                     f"(tg-login.py), затем запуск брокера")
        os.makedirs(os.path.dirname(session), exist_ok=True)
        proxy = tg_profile.parse_proxy(self.env.get("TG_PROXY", ""))
        self.client = TelegramClient(session, int(api_id), api_hash, proxy=proxy)
        await self.client.connect()
        if not await self.client.is_user_authorized():
            sys.exit("tg-broker: сессия не авторизована — нужен вход (tg-login.py)")
        me = await self.client.get_me()
        print(f"tg-broker: вошёл как @{me.username} id={me.id}; сессия {session}",
              flush=True)

        group_key = self.profile["group_key"]
        raw = self.env.get(group_key) or self.profile.get("group_default") or ""
        self.entity = int(raw) if str(raw).lstrip("-").isdigit() else raw or None

        @self.client.on(events.NewMessage(chats=self.entity) if self.entity
                        else events.NewMessage())
        async def _on_event(event):  # noqa: ANN001
            if not self.subscribers:
                return
            msg = event.message
            payload = {
                "event": "message",
                "id": msg.id,
                "date": msg.date.isoformat() if msg.date else None,
                "sender_id": event.sender_id,
                "topic": getattr(msg, "reply_to", None) and msg.reply_to.reply_to_top_id,
                "text": (msg.raw_text or "")[:200],
            }
            for q in list(self.subscribers):
                q.put_nowait(payload)

    async def close(self):
        if self.client:
            await self.client.disconnect()

    # --- операции -------------------------------------------------------
    async def whoami(self):
        me = await self.client.get_me()
        return {"ok": True, "username": me.username, "id": me.id}

    def _target(self, target):
        if target in (None, "", "chat"):
            return self.entity
        return int(target)

    async def read(self, target, limit=20, min_id=0):
        entity = self._target(target)
        msgs = []
        async for m in self.client.iter_messages(entity, limit=int(limit),
                                                 min_id=int(min_id)):
            msgs.append({
                "id": m.id,
                "date": m.date.isoformat() if m.date else None,
                "sender_id": m.sender_id,
                "topic": getattr(m, "reply_to", None) and m.reply_to.reply_to_top_id,
                "text": (m.raw_text or "")[:400],
            })
        return {"ok": True, "count": len(msgs), "messages": msgs}

    async def send(self, target, text):
        entity = self._target(target)
        topic = None if target in (None, "", "chat") else int(target)
        sent = await self.client.send_message(entity, text, reply_to=topic)
        return {"ok": True, "id": sent.id}

    async def watch(self, writer, target):
        # подписка: сокет держится открытым, брокер пишет JSON-строки
        entity = self._target(target)
        queue: asyncio.Queue = asyncio.Queue()
        self.subscribers.append(queue)
        try:
            while True:
                item = await queue.get()
                writer.write((json.dumps(item, ensure_ascii=False) + "\n").encode())
                await writer.drain()
        finally:
            self.subscribers.remove(queue)

    async def handle(self, reader, writer):
        try:
            line = await reader.readline()
            if not line:
                return
            req = json.loads(line.decode() or "{}")
            op = req.get("op")
            if op == "whoami":
                res = await self.whoami()
            elif op == "read":
                res = await self.read(req.get("target"), req.get("limit", 20),
                                      req.get("min_id", 0))
            elif op == "send":
                res = await self.send(req.get("target"), req.get("text", ""))
            elif op == "watch":
                await self.watch(writer, req.get("target"))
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
        sys.exit("tg-broker: ключ уже занят другим процессом (сторож/вход) — "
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
            await asyncio.gather(server.serve_forever(), broker.client.run_until_disconnected())
    finally:
        await broker.close()
        os.close(lock_fd)


if __name__ == "__main__":
    asyncio.run(amain())
