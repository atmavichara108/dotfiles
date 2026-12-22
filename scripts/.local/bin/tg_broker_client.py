#!/usr/bin/env python3
"""tg_broker_client — тонкий клиент к tg-broker (единственному владельцу ключа).

Потребитель НЕ открывает сессию Telegram сам: он говорит с брокером по
локальному сокету. Так ключ всегда используется одним процессом, и вход
владельца нельзя убить вторым подключением (AuthKeyDuplicated).
"""
import json
import os
import socket
import time
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402


def sock_path():
    return os.path.expanduser(tg_profile.BROKER_SOCKET)


def available(wait_sec=0):
    """Брокер поднят и отвечает (сокет есть и живой).

    wait_sec>0 — ждать появления/ответа до N секунд: окно рестарта брокера не
    должно толкать чтение в прямой Telethon-путь (там замок ключа, и выходило
    одно сообщение «ключ занят» на два разных случая — заявка ЦУ 11.12).
    """
    path = sock_path()
    deadline = time.time() + max(0.0, float(wait_sec or 0))
    while True:
        if os.path.exists(path):
            try:
                call("ping", timeout=5)
                return True
            except Exception:  # noqa: BLE001
                pass
        if time.time() >= deadline:
            return False
        time.sleep(0.5)
    try:  # недостижимо; оставлено для читаемости структуры
        return False
    except Exception:  # noqa: BLE001
        return False


# Долгие операции (скачивание крупных файлов на хост) не укладываются в 60 с:
# без этого клиент рвёт соединение, а брокер продолжает качать «в пустоту».
LONG_OPS = {"download_to": 1800}


def call(op, timeout=60, **kwargs):
    timeout = max(timeout, LONG_OPS.get(op, 0))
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
