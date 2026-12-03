#!/usr/bin/env python3
"""tg_broker_shim — Telethon-совместимый клиент поверх tg-broker.

Зачем: у каждого канала был свой сторож-копия, и каждый открывал сессию сам.
Копия ключа = смерть входа (AuthKeyDuplicated). Вместо переписывания четырёх
сторожей подменяем им TelegramClient: снаружи всё как раньше (get_me,
iter_messages, add_event_handler, get_entity), внутри — запросы к брокеру,
единственному владельцу ключа.

Подмена ставится один раз в ядре (tg-watch.py) и действует для всех, кто его
импортирует. Если брокера нет, ничего не подменяется — работает прежний путь.
"""
import asyncio
import datetime as _dt
import json
import os
import sys
import threading


def _watch_state_path(profile):
    return os.path.expanduser(f"~/.local/state/{profile}-tg/watch-last.json")


def _load_last_id(profile):
    """Последний доставленный id по каналу: переживает рестарт сторожа и
    брокера (инцидент 02.12 — тишина без догона после обрыва/рестарта)."""
    try:
        with open(_watch_state_path(profile), encoding="utf-8") as f:
            return int(json.load(f).get("last_id", 0))
    except Exception:  # noqa: BLE001 — нет файла/битый = начинаем с нуля
        return 0


def _init_last_id(bc, profile, target, last_id):
    """Инициализация позиции при первом старте (state-файла нет): текущий
    максимум чата через read(limit=1). Без неё разрыв до первого события
    уходит live-only — дефект пробы 2 (ЦУ 03.12). Ошибка → 0: позиция
    запишется первым живым событием."""
    if last_id:
        return last_id
    try:
        res = bc.call("read", profile=profile, target=target, limit=1)
        msgs = res.get("messages") or []
        if msgs:
            newest = max(int(m.get("id", 0)) for m in msgs)
            sys.stderr.write(
                f"tg-shim: init {profile} target={target} → last_id={newest}\n")
            return newest
        sys.stderr.write(
            f"tg-shim: init {profile} target={target} → пусто "
            f"(ok={res.get('ok')}, error={res.get('error')})\n")
    except Exception as exc:  # noqa: BLE001 — брокер/сеть недоступны
        sys.stderr.write(
            f"tg-shim: init {profile} target={target} → ошибка "
            f"{type(exc).__name__}: {exc}\n")
    return 0


def _save_last_id(profile, last_id):
    """Атомарно (tmp+replace), файл 0600. Ошибка не фатальна: потеря =
    повторный догон при следующем watch, а не потеря событий."""
    path = _watch_state_path(profile)
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"last_id": int(last_id)}, f)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception:  # noqa: BLE001
        pass


class _Sender:
    __slots__ = ("username", "first_name", "last_name", "id")

    def __init__(self, name, uid=None):
        self.username = name or ""
        self.first_name = ""
        self.last_name = ""
        self.id = uid


class _ReplyTo:
    __slots__ = ("reply_to_msg_id", "reply_to_top_id", "forum_topic",
                 "quote_text", "quote_offset")

    def __init__(self, row):
        self.reply_to_msg_id = row.get("reply_to_msg_id")
        self.reply_to_top_id = row.get("reply_to_top_id")
        self.forum_topic = self.reply_to_top_id is not None
        self.quote_text = row.get("quote_text")
        self.quote_offset = row.get("quote_offset")


class _Me:
    __slots__ = ("id", "username", "first_name", "last_name")

    def __init__(self, data):
        self.id = data.get("id")
        self.username = data.get("username") or ""
        self.first_name = ""
        self.last_name = ""


class Message:
    """Минимальный слепок сообщения, достаточный для сборки строки журнала."""

    async def get_sender(self):
        """Как у Telethon: отправитель сообщения (иначе сторож не узнаёт владельца)."""
        return self.sender

    async def get_chat(self):
        return None

    def __init__(self, row, out=False):
        self.id = row.get("id")
        self.chat_id = row.get("chat_id")
        self.text = row.get("text_preview") or ""
        self.raw_text = self.text
        iso = row.get("date") or ""
        try:
            self.date = _dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            self.date = None
        self.out = bool(out)
        self.sender_id = None
        self.sender = _Sender(row.get("from") or "")
        self.reply_to = _ReplyTo(row) if row.get("reply_to_top_id") is not None \
            or row.get("reply_to_msg_id") is not None else None
        self.photo = None
        self.document = None
        self.media = None


class _Event:
    """Обёртка shim-сообщения под Telethon-событие (events.NewMessage.Event).

    Поддерживает обе конвенции сторожей:
      * forks (portal/serp/dv/trademind, tg-watch): m = event.message —
        поле message есть;
      * tg-guard: handle(m) с прямым m.id / m.text / m.media / m.get_sender()
        — недостающие атрибуты делегируются обёрнутому Message через
        __getattr__.

    chat_id берётся из сообщения/строки события, если доступен; иначе None
    (шим работает в scope одного чата профиля, реальный chat_id нижнего
    уровня здесь не известен).

    Сырой Message не подходит ни для одной конвенции: у него нет поля
    message, AttributeError падал в try/except насоса
    (tg_broker_shim.py:278-279 до фикса) и событие бесследно терялось;
    доставлялся только 20-с досмотром sync_portal (wake=catchup).
    """

    __slots__ = ("message", "id", "chat_id", "is_private", "out")

    def __init__(self, msg):
        self.message = msg
        self.id = getattr(msg, "id", None)
        self.chat_id = getattr(msg, "chat_id", None)
        self.is_private = False
        self.out = getattr(msg, "out", False)

    def __getattr__(self, name):
        """Делегирование неизвестных атрибутов обёрнутому сообщению.

        Позволяет стилю tg-guard (handle(m) с прямым m.id/m.text/m.media/
        m.get_sender()) работать на одном и том же объекте события.
        """
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self.message, name)


def _log_handler_error(handler, msg_id, exc):
    """Сбой обработчика в stderr: id сообщения + тип ошибки. Не глушим."""
    sys.stderr.write(
        "tg-shim: handler %r failed on msg id=%s: %s: %s\n"
        % (getattr(handler, "__name__", handler), msg_id,
           type(exc).__name__, exc))


def _on_handler_done(fut, handler, msg_id):
    """Done-обратный вызов насоса: исключение корутины-обработчика — в stderr."""
    try:
        exc = fut.exception()
    except asyncio.CancelledError:  # noqa: BLE001
        return
    if exc is not None:
        _log_handler_error(handler, msg_id, exc)


class _Entity:
    """Минимальный «чат»: код сторожей читает entity.id."""

    __slots__ = ("id", "title", "username")

    def __init__(self, cid, title=""):
        self.id = cid
        self.title = title
        self.username = ""


class _TopicsResult:
    __slots__ = ("topics",)

    def __init__(self, ids):
        self.topics = [type("T", (), {"id": i})() for i in ids]


class BrokerClient:
    """Тот же интерфейс, что у TelegramClient, но сессию не открывает."""

    def __init__(self, session=None, api_id=None, api_hash=None, proxy=None,
                 *args, **kwargs):  # noqa: ANN001
        import tg_broker_client
        self._bc = tg_broker_client
        self._profile = self._profile_name()
        self._handlers = []
        self._pump = None
        self._running = True
        self._loop = None

    @staticmethod
    def _profile_name():
        import tg_profile
        return tg_profile.get_profile()

    # --- жизненный цикл ---------------------------------------------------
    async def connect(self):
        return True

    async def disconnect(self):
        self._running = False

    async def is_user_authorized(self):
        return True

    def is_connected(self):
        try:
            return self._bc.available()
        except Exception:  # noqa: BLE001
            return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.disconnect()
        return False

    def run_until_disconnected(self):
        async def _wait():
            while self._running:
                await asyncio.sleep(1)
        return _wait()

    # --- запросы ----------------------------------------------------------
    async def get_me(self):
        return _Me(self._bc.call("whoami"))

    async def get_entity(self, target):
        if isinstance(target, int):
            return _Entity(target)
        s = str(target)
        if s.lstrip("-").isdigit():
            return _Entity(int(s))
        return target

    async def __call__(self, request):
        name = type(request).__name__
        if name == "GetParticipantsRequest":
            chat = getattr(request, "channel", None)
            cid = getattr(chat, "id", chat)
            res = self._bc.call("admins", profile=self._profile, chat=cid)
            if not res.get("ok"):
                raise RuntimeError(res.get("error"))
            users = [type("U", (), {"id": u.get("id")})()
                     for u in res.get("users") or []]
            return type("R", (), {"users": users, "participants": []})()
        if name == "GetForumTopicsRequest":
            res = self._bc.call("topics", profile=self._profile)
            if not res.get("ok"):
                raise RuntimeError(res.get("error"))
            return _TopicsResult(res.get("topics") or [])
        raise NotImplementedError(f"shim: запрос {name} не поддержан")

    async def iter_messages(self, entity, limit=None, min_id=0, reverse=False,
                            reply_to=None, **kwargs):  # noqa: ANN001
        target = reply_to if reply_to is not None else self._target_for(entity)
        res = self._bc.call("read", profile=self._profile, target=target,
                            limit=limit or 100, min_id=min_id or 0)
        if not res.get("ok"):
            raise RuntimeError(res.get("error"))
        msgs = [Message(m.get("row") or {}, bool(m.get("out")))
                for m in res.get("messages") or []]
        msgs.sort(key=lambda m: m.id)
        if not reverse:
            msgs = list(reversed(msgs))
            if limit:
                msgs = msgs[:limit]
        for m in msgs:
            yield m

    def _target_for(self, entity=None):
        import tg_profile
        prof = tg_profile.profile(self._profile)
        if prof.get("chat_scope"):
            return "chat"
        # Топиковый профиль: watch/read с target="chat" в брокере — отказ
        # («нужен явный топик»), поэтому у ssa/serp/dv не было ни state,
        # ни live через pump (проба 3). Единственный разрешённый топик —
        # единственный осмысленный дефолт.
        for key in ("read_topics", "allowed_topics"):
            topics = prof.get(key)
            if topics and len(topics) == 1:
                return next(iter(topics))
        return None

    async def get_messages(self, entity, limit=20, min_id=0, reply_to=None,
                           **kwargs):  # noqa: ANN001
        """Как у Telethon: список сообщений (сначала новые)."""
        msgs = []
        async for m in self.iter_messages(entity, limit=limit, min_id=min_id,
                                          reverse=True, reply_to=reply_to):
            msgs.append(m)
        return list(reversed(msgs))

    async def send_message(self, entity, text, reply_to=None, **kwargs):  # noqa: ANN001
        target = reply_to if isinstance(reply_to, int) else self._target_for(entity)
        if target is None:
            raise RuntimeError("shim: для отправки нужен явный топик")
        res = self._bc.call("send", profile=self._profile, target=target,
                            text=text)
        if not res.get("ok"):
            raise RuntimeError(res.get("error"))
        return type("Sent", (), {"id": res.get("id")})()

    # --- события ----------------------------------------------------------
    def add_event_handler(self, handler, event=None):  # noqa: ANN001
        loop = asyncio.get_event_loop()
        self._loop = loop
        self._handlers.append(handler)
        if self._pump is None:
            target = self._target_for()
            prof = self._profile

            def pump():
                # Переподключение с догоном: при каждом watch передаём min_id =
                # последний доставленный id (переживает рестарт сторожа и
                # брокера); брокер отдаёт пропущенное с catchup:true, затем live.
                import time as _time
                last_id = _load_last_id(prof)
                if last_id == 0:
                    last_id = _init_last_id(self._bc, prof,
                                            target if target else "chat",
                                            last_id)
                    if last_id:
                        _save_last_id(prof, last_id)
                while True:
                    try:
                        sys.stderr.write(
                            f"tg-shim: watch {prof} target="
                            f"{target if target else 'chat'} min_id={last_id}\n")
                        for ev in self._bc.watch(
                                profile=prof, target=target if target else "chat",
                                min_id=last_id):
                            if ev.get("ok") is False:
                                sys.stderr.write(
                                    f"tg-shim: watch {prof} отказ брокера: "
                                    f"{ev.get('error')}\n")
                                break  # к ретраю через sleep 2
                            if ev.get("event") == "catchup_error":
                                sys.stderr.write(
                                    f"tg-shim: догон {prof} не удался: "
                                    f"{ev.get('error')} (live продолжается)\n")
                                continue
                            row = ev.get("row") or {}
                            msg = Message(row, bool(ev.get("out")))
                            mid = getattr(msg, "id", None)
                            if isinstance(mid, int) and mid <= last_id:
                                continue  # дубль: backlog/live пересечение
                            if ev.get("catchup"):
                                sys.stderr.write(
                                    f"tg-shim: catchup {prof} id={mid}\n")
                            for h in list(self._handlers):
                                try:
                                    res = h(_Event(msg))
                                except Exception as exc:  # не глушим сбой обработчика
                                    _log_handler_error(h, mid, exc)
                                    continue
                                if asyncio.iscoroutine(res):
                                    fut = asyncio.run_coroutine_threadsafe(res, loop)
                                    fut.add_done_callback(
                                        lambda f, _h=h, _mid=mid:
                                        _on_handler_done(f, _h, _mid))
                            if isinstance(mid, int):
                                last_id = mid
                                _save_last_id(prof, last_id)
                    except Exception:  # брокер недоступен — пауза и ретрай, как было
                        pass
                    _time.sleep(2)

            self._pump = threading.Thread(target=pump, name="tg-shim-watch",
                                          daemon=True)
            self._pump.start()


def install(verbose=True):
    """Подменить Telethon на шим, если брокер поднят.

    Возвращает True (подменено). False — брокера нет вовсе (сокета нет).
    RuntimeError — сокет есть, но брокер не отвечает: это авария, а не повод
    открывать ключ напрямую.
    """
    try:
        import os
        import tg_broker_client
        if not os.path.exists(tg_broker_client.sock_path()):
            return False
        if not tg_broker_client.available():
            raise RuntimeError("сокет брокера есть, но он не отвечает")
    except RuntimeError:
        raise
    except Exception:  # noqa: BLE001
        return False
    import telethon
    telethon.TelegramClient = BrokerClient
    if verbose:
        import sys
        sys.stderr.write("tg-watch: ключ у брокера — Telethon-клиент заменён "
                         "на шим (своя сессия не открывается)\n")
    return True
