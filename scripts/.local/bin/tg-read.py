#!/usr/bin/env python3
"""tg-read — чтение новых сообщений ОДНОГО топика рабочей группы (профиль SSA
по умолчанию; TG_PROFILE=dv — кабинет dv-hub, топик 1399).

Read-only, ничего не отправляет. Fail-closed: живое чтение ТОЛЬКО с explicit
--topic ID; без топика, с неизвестным топиком или неизвестным флагом — отказ,
никакого group-wide read.

Использование:
  python3 tg-read.py --help
  python3 tg-read.py --topic ID [--limit N] [--since-id ID] [--no-save]
Вывод: JSON-строки {id, topic, date, from, text} в stdout.
Маркер последнего прочитанного — per-topic: <state-профиля>/last_id_<topic>
(--since-id перекрывает маркер разово; --no-save не двигает маркер).

Зависимость: telethon (системно). Секреты — только env-файл профиля.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402

_PROFILE = tg_profile.profile()
ENV_FILE, SESSION, STATE_DIR = tg_profile.paths()

USAGE = """tg-read --topic ID | --address СТРОКА [--limit N] [--since-id ID] [--no-save]
  --topic ID   ID форумного топика (обязателен; без него чтения нет)
  --address S  адрес чата: @username, invite-ссылка t.me/+hash, id или название;
               неизвестный адрес — ошибка (без подмены на чат профиля)
  --limit N    сколько сообщений (default 20)
  --since-id ID  читать только новее ID (разово, маркер не трогает)
  --no-save    не двигать per-topic маркер last_id_<topic>
Вывод: JSON {id, topic, date, from, text}."""


async def main():
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        print(USAGE)  # безвредно: до сети, env и маркеров не доходим
        return
    limit = 20
    since = None
    save = True
    topic = None
    address = None
    known_vals = set()
    if "--limit" in argv:
        i = argv.index("--limit")
        limit = int(argv[i + 1])
        known_vals.update([argv[i + 1]])
    if "--since-id" in argv:
        i = argv.index("--since-id")
        since = int(argv[i + 1])
        known_vals.update([argv[i + 1]])
    if "--topic" in argv:
        i = argv.index("--topic")
        topic = int(argv[i + 1])
        known_vals.update([argv[i + 1]])
    if "--address" in argv:
        i = argv.index("--address")
        address = argv[i + 1]
        known_vals.update([argv[i + 1]])
    if "--no-save" in argv:
        save = False
    # строже: любой токен вне известных флагов/значений — отказ
    allowed = {"--limit", "--since-id", "--topic", "--no-save", "--address"} | known_vals
    stray = [a for a in argv if a not in allowed]
    if stray:
        sys.exit(f"tg-read: неизвестные аргументы {stray} — отказ (см. --help)")
    # --address + --topic — законное сочетание: топик внутри указанной группы
    if address and not _PROFILE.get("chat_scope"):
        sys.exit(f"tg-read: профиль {_PROFILE['name']} не chat-scope — "
                 "чтение чужого чата по адресу запрещено")
    if topic is None and address is None:
        if _PROFILE.get("chat_scope"):
            # chat-scope (portal): чтение ВСЕГО чата — легальный режим
            # профиля, а не group-wide read (для обычных профилей запрещён).
            pass
        else:
            sys.exit("tg-read: нет --topic ID — живое чтение запрещено "
                     "(fail-closed, group-wide read отключён; см. --help)")
    # whitelist чтения профиля (dv: только свой кабинет) — отказ ДО сети
    read_scope = _PROFILE.get("read_topics")
    if read_scope is not None and not address and topic not in read_scope:
        tg_profile.journal_append({"action": "read-refused", "topic": topic,
                                   "reason": "outside-read-scope"})
        sys.exit(f"tg-read: профиль {_PROFILE['name']}: чтение только топиков "
                 f"{sorted(read_scope)} — отказ ДО сети (см. --help)")
    chat_scope = _PROFILE.get("chat_scope")
    # Каталог состояния профиля может ещё не существовать (новый профиль):
    # создаём заранее, иначе чтение падает на записи last_id (дефект 11.12).
    os.makedirs(STATE_DIR, exist_ok=True)
    last_file = (os.path.join(STATE_DIR, "last_id_chat") if topic is None
                 else os.path.join(STATE_DIR, f"last_id_{topic}"))
    if address and "--since-id" not in argv:
        since = None  # у произвольного адреса своего маркера нет — читаем с начала
    if since is None and not address and os.path.exists(last_file):
        with open(last_file) as f:
            since = int((f.read().strip() or "0"))

    try:
        env = tg_profile.load_env(ENV_FILE)
    except OSError:  # профиль без env (hr/eva): через брокера работает, env — только для fallback
        env = {}
    api_id = env.get("TG_API_ID", "")
    api_hash = env.get("TG_API_HASH", "")
    # group_key может отсутствовать: профиль с фиксированным чатом
    # (chat_scope) объявляет его в group_default — ID не секрет.
    group = env.get(_PROFILE["group_key"], "") or _PROFILE.get("group_default", "")
    proxy = tg_profile.parse_proxy(env.get("TG_PROXY", ""))
    # Валидация env перенесена в fallback-ветку: пока брокер жив, env не нужен
    # вообще (дефект 14.12 — tg-read отказывал профилям без секретов в env,
    # хотя читал успешно через брокера; у профилей eva/hr тот же класс).

    # Брокер — единственный владелец ключа. Пока он поднят, читаем ТОЛЬКО через
    # него: прямой коннект к сессии запрещён (второй потребитель ключа = смерть
    # входа, AuthKeyDuplicated).
    try:
        import tg_broker_client
        broker_up = tg_broker_client.available(wait_sec=10)
    except Exception:  # noqa: BLE001
        tg_broker_client = None
        broker_up = False
    scope_txt = ("address" if address else "chat") if chat_scope else f"topic={topic}"
    if broker_up:
        target = address if address else (topic if topic is not None else "chat")
        if address:
            save = False  # маркеров для произвольных адресов не ведём
        if topic is not None:
            tp = tg_broker_client.call("topics", profile=_PROFILE["name"],
                                       **({"target": address} if address else {}))
            if not tp.get("ok"):
                sys.exit(f"tg-read: брокер: {tp.get('error')}")
            known = set(tp.get("topics") or [])
            if topic not in known:
                sys.exit(f"tg-read: топика {topic} нет в группе "
                         f"(есть: {sorted(known)}) — отказ")
        call_kwargs = {"profile": _PROFILE["name"], "target": target,
                       "limit": limit, "min_id": since or 0}
        if topic is not None:
            call_kwargs["topic"] = topic
        res = tg_broker_client.call("read", **call_kwargs)
        if not res.get("ok"):
            sys.exit(f"tg-read: брокер: {res.get('error')}")
        out = []
        for m in res.get("messages") or []:
            out.append({"id": m["id"],
                        "topic": topic if topic is not None else m.get("topic"),
                        "date": m.get("date", ""),
                        "from": m.get("from", ""),
                        "text": m.get("text", "")})
        for row in out:
            print(json.dumps(row, ensure_ascii=False))
        if save and out:
            with open(last_file, "w") as f:
                f.write(str(out[-1]["id"]))
        sys.stderr.write(f"tg-read: {scope_txt} новых={len(out)} "
                         f"(since={since or 0}, через брокер)\n")
        return

    sys.stderr.write("tg-read: брокер недоступен (ждём 10 с — вероятно рестарт) — "
                     "осознанный fallback на прямой Telethon; ключ будет занят, "
                     "если брокер поднялся позже\n")
    # Здесь env обязателен: прямой коннект — это ключ и адрес чата. Профили без
    # секретов в env при живом брокере работают; этот отказ только для обхода.
    if not api_id or not api_hash or not group:
        sys.exit(f"tg-read: fallback отключён — нет TG_API_ID/TG_API_HASH/"
                 f"{_PROFILE['group_key']} в " + ENV_FILE + "; почини брокер "
                 "(systemctl --user restart tg-broker) и читай через него")
    if not os.path.exists(SESSION) or os.path.getsize(SESSION) == 0:
        sys.exit("tg-bridge: нет действующей сессии " + SESSION + " — "
                 "сначала вход: tg-login.py (профиль " + _PROFILE["name"]
                 + "); пустой файл сессии убери, если появился")
    try:
        from telethon import TelegramClient
    except ImportError:
        sys.exit("tg-read: нет telethon (владелец ставит: pip install --user telethon)")
    try:
        import python_socks  # noqa: F401  (нужен telethon для TG_PROXY)
    except ImportError:
        if proxy is not None:
            sys.exit("tg-read: задан TG_PROXY, но нет python-socks "
                     "(владелец ставит: pip install --user 'python-socks[asyncio]')")

    # один вход на аккаунт: второй одновременный коннект убивает ключ
    _key_lock_fd = tg_profile.lock_key(SESSION)
    async with TelegramClient(SESSION, int(api_id), api_hash,
                              proxy=proxy) as client:
        ent = await client.get_entity(int(group))
        if topic is not None:
            topics = await _topic_ids(client, ent)
            if topic not in topics:
                sys.exit(f"tg-read: топика {topic} нет в группе "
                         f"(есть: {sorted(topics)}) — отказ")
        msgs = await client.get_messages(
            ent, limit=limit, min_id=since or 0,
            **({"reply_to": topic} if topic is not None else {}))
        out = []
        for m in sorted(msgs, key=lambda x: x.id):
            sender = ""
            try:
                s = await m.get_sender()
                sender = (getattr(s, "username", "") or
                          f"{getattr(s, 'first_name', '')} {getattr(s, 'last_name', '')}".strip()
                          or str(getattr(s, "id", "")))
            except Exception:  # noqa: BLE001
                sender = "?"
            out.append({"id": m.id,
                        "topic": topic,
                        "date": m.date.isoformat() if m.date else "",
                        "from": sender,
                        "text": m.text or ""})
        for row in out:
            print(json.dumps(row, ensure_ascii=False))
        if save and out:
            with open(last_file, "w") as f:
                f.write(str(out[-1]["id"]))
        scope_txt = "chat" if chat_scope else f"topic={topic}"
        sys.stderr.write(f"tg-read: {scope_txt} новых={len(out)} "
                         f"(since={since or 0})\n")


async def _topic_ids(client, entity):
    """ID существующих топиков (только метаданные заголовков, без текстов)."""
    from telethon.tl.functions.messages import GetForumTopicsRequest
    r = await client(GetForumTopicsRequest(
        peer=entity, offset_date=None, offset_id=0, offset_topic=0, limit=100))
    return {t.id for t in r.topics}


if __name__ == "__main__":
    asyncio.run(main())
