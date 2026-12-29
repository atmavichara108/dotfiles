#!/usr/bin/env python3
"""tg_broker_client — тонкий клиент к tg-broker (единственному владельцу ключа).

Потребитель НЕ открывает сессию Telegram сам: он говорит с брокером по
локальному сокету. Так ключ всегда используется одним процессом, и вход
владельца нельзя убить вторым подключением (AuthKeyDuplicated).
"""
import json
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402


def sock_path():
    """Сокет активного экземпляра брокера: TG_BROKER_SOCKET перекрывает
    (второй аккаунт Р-140 → owner-broker.sock)."""
    return os.path.expanduser(os.environ.get("TG_BROKER_SOCKET",
                                             tg_profile.BROKER_SOCKET))


def available(wait_sec: int | None = None) -> bool:
    """Брокер поднят и отвечает (сокет есть и живой).

    wait_sec принят для совместимости с вызовами tg-read/tg-attach
    (ожидание рестарта брокера — простой повторный ping, дефект 29.12:
    TypeError от неожиданного аргумента глотался и читался как «брокер
    недоступен» при живом брокере).
    """
    path = sock_path()
    if not os.path.exists(path):
        return False
    try:
        call("ping", timeout=5)
        return True
    except Exception:  # noqa: BLE001
        return False


def call(op, timeout=60, **kwargs):
    path = sock_path()
    if not os.path.exists(path):
        raise RuntimeError(
            "tg-broker не запущен (нет сокета). Запусти: "
            "systemctl --user start tg-broker.service"
        )
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((json.dumps({"op": op, **kwargs},
                              ensure_ascii=False) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode() or "{}")
    finally:
        s.close()


def watch(profile="ssa", target="chat", timeout=None, min_id=0):
    """Генератор входящих событий: {"event":"message","profile":..,"row":..}.

    min_id>0 — брокер сначала отдаёт пропущенное (id>min_id) с пометкой
    catchup:true, затем live: обрыв потока/рестарт больше не даёт тишины.
    """
    path = sock_path()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    if timeout is not None:
        s.settimeout(timeout)
    s.connect(path)
    s.sendall((json.dumps({"op": "watch", "profile": profile,
                           "target": target, "min_id": int(min_id or 0)})
               + "\n").encode())
    buf = b""
    try:
        while True:
            chunk = s.recv(65536)
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    yield json.loads(line.decode())
    finally:
        s.close()
