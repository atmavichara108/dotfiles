#!/usr/bin/env python3
"""tg-chats — список диалогов аккаунта и разрешение адреса чата.

Зачем: неизвестный адрес раньше мог молча подмениться чатом профиля.
Теперь адрес либо разрешается в id (с проверкой, что аккаунт в чате состоит),
либо даёт явную ошибку — без подмены.

Использование:
  python3 tg-chats.py list [N]          # диалоги: id, название, тип, форум?
  python3 tg-chats.py resolve <адрес>   # @username | t.me/+hash | id | название

Адрес: invite-ссылка должна быть уже принята аккаунтом; не принята — отказ
«приглашение не принято», без автоматического вступления.
Секретов не печатает: только id/названия из ответа брокера.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_broker_client  # noqa: E402

USAGE = """tg-chats <list [N] | resolve <адрес>>
  list [N]        диалоги аккаунта (default 200): id, title, kind, forum
  resolve <адрес> @username | t.me/+hash | числовой id | название чата"""


def main():
    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    cmd = argv[0]
    try:
        if cmd == "list":
            limit = int(argv[1]) if len(argv) > 1 else 200
            res = tg_broker_client.call("dialogs", limit=limit)
        elif cmd == "resolve":
            if len(argv) < 2:
                sys.exit("tg-chats: нужен адрес (см. --help)")
            res = tg_broker_client.call("resolve", address=" ".join(argv[1:]))
        else:
            sys.exit(f"tg-chats: неизвестная команда {cmd!r} (см. --help)")
    except Exception as exc:  # noqa: BLE001 — брокер недоступен/ошибка
        sys.exit(f"tg-chats: {type(exc).__name__}: {exc}")
    if not res.get("ok"):
        sys.exit(f"tg-chats: {res.get('error')}")
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
