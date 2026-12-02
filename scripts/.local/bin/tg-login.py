#!/usr/bin/env python3
"""tg-login — вход владельца в аккаунт моста (один раз на аккаунт).

Правило «один вход» (слово владельца 02.12.2026): вход выполняется ВЛАДЕЛЬЦЕМ
один раз, и после него ни один потребитель не может сломать ключ. Механизм:
  - сессия одна на аккаунт (tg_profile.AUTH_SESSION), копий не делаем;
  - пока идёт вход, никто другой к сессии не подключён (flock);
  - если файл сессии содержит уже убитый ключ (AuthKeyDuplicated и родня),
    он откладывается в сторону и вход идёт в НОВЫЙ файл, а не поверх мёртвого.

Запуск ВЛАДЕЛЬЦЕМ в своём терминале (агент stdin не имеет):
  python3 tg-login.py
Спросит телефон (+7...), затем код из Telegram, затем пароль 2FA (если включён).
Ничего не читает и не отправляет.
"""
import asyncio
import fcntl
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tg_profile  # noqa: E402

_PROFILE = tg_profile.profile()
ENV_FILE, _PROFILE_SESSION, _STATE_DIR = tg_profile.paths()


def load_env(path):
    """Оставлено для совместимости (см. tg_profile.load_env)."""
    return tg_profile.load_env(path)


def _dead_errors():
    """Классы ошибок: ключ убит навсегда (повторный вход в тот же файл
    бессмысленен — нужен новый файл)."""
    from telethon import errors
    names = (
        "AuthKeyDuplicatedError",
        "AuthKeyUnregisteredError",
        "AuthKeyInvalidError",
        "UserDeactivatedError",
    )
    return tuple(getattr(errors, n) for n in names if hasattr(errors, n))


def _set_aside(path):
    """Отложить мёртвый файл сессии в сторону (не удалять). Возвращает путь."""
    stamp = time.strftime("%Y%m%dT%H%M%S")
    dead = f"{path}.dead.{stamp}"
    os.replace(path, dead)
    journal = f"{path}-journal"
    if os.path.exists(journal):
        os.replace(journal, f"{dead}-journal")
    return dead


def _take_lock(path):
    """Эксклюзивная блокировка сессии на время входа. Возвращает (fd, path)."""
    lock_path = f"{path}.lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        sys.exit(
            "tg-login: сессия занята другим процессом (сторож или брокер).\n"
            "Останови потребителей и повтори:\n"
            "  systemctl --user stop tg-broker.service tg-guard.service "
            "trademind-tg-guard.service\n"
            "  python3 " + os.path.abspath(__file__)
        )
    return fd


async def main():
    if "--help" in sys.argv or "-h" in sys.argv:
        print("tg-login [--session-name NAME]: интерактивный логин владельца, "
              "сеть — только auth; ничего не читает и не отправляет.")
        return
    args = list(sys.argv[1:])
    session_name = ""
    if "--session-name" in args:
        i = args.index("--session-name")
        if i + 1 >= len(args):
            sys.exit("tg-login: --session-name без значения — отказ")
        session_name = args[i + 1]
        if ("/" in session_name or "\\" in session_name
                or session_name.startswith(".")):
            sys.exit("tg-login: --session-name — только имя файла в "
                     "state профиля (без путей)")
        del args[i:i + 2]
    stray = [a for a in args if a.startswith("-")]
    if stray:
        sys.exit(f"tg-login: неизвестные аргументы {stray} — отказ")

    # Один вход на аккаунт: пишем в общий файл авторизации, а не в копию.
    if session_name:
        session_path = os.path.join(os.path.expanduser(_STATE_DIR), session_name)
    else:
        session_path = os.path.expanduser(tg_profile.AUTH_SESSION)
    # Без expanduser путь с «~» создаёт буквальный каталог «~» в домашней папке
    # (дефект 02.12.2026: вход уходил в ~/~/… и «терялся»).
    if not os.path.isabs(session_path):
        sys.exit(f"tg-login: путь сессии не абсолютный ({session_path}) — отказ")

    env = load_env(ENV_FILE)
    if not env.get("TG_API_ID") or not env.get("TG_API_HASH"):
        sys.exit("tg-login: заполни TG_API_ID/TG_API_HASH в " + ENV_FILE)

    from telethon import TelegramClient
    proxy = tg_profile.parse_proxy(env.get("TG_PROXY", ""))
    if proxy is not None:
        try:
            import python_socks  # noqa: F401
        except ImportError:
            sys.exit("tg-login: нужен python-socks "
                     "(pip install --user --break-system-packages 'python-socks[asyncio]')")

    lock_fd = _take_lock(session_path)
    os.makedirs(os.path.dirname(session_path), exist_ok=True)

    for attempt in (1, 2):
        try:
            async with TelegramClient(session_path, int(env["TG_API_ID"]),
                                      env["TG_API_HASH"], proxy=proxy) as client:
                me = await client.get_me()
            print(f"tg-login: ok, вошёл как @{me.username} id={me.id}")
            print(f"tg-login: сессия — {session_path}")
            print("tg-login: ключ теперь один на аккаунт; читать/писать можно "
                  "сразу (tg-read/tg-send), сторож — после перевода на брокера")
            break
        except _dead_errors() as exc:
            if attempt == 2:
                os.close(lock_fd)
                sys.exit(f"tg-login: ключ снова убит ({type(exc).__name__}) — "
                         "стоп, разбираемся с потребителями сессии")
            dead = _set_aside(session_path)
            print(f"tg-login: прежний ключ убит ({type(exc).__name__}); "
                  f"отложен в {dead}; вход идёт в новый файл")
    os.close(lock_fd)


if __name__ == "__main__":
    asyncio.run(main())
