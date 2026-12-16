#!/usr/bin/env python3
"""permapark-tg-guard — push-сторож рабочей группы (мандат ЦУ 11.12).
Профиль и юнит берутся из Environment своего юнита: TG_GUARD_PROFILE (default
permapark), TG_GUARD_UNIT, TG_WAKE_SESSION_ID/TITLE, TG_OWNER_USER. Один скрипт
на все группы — копия под каждую группу разошлась бы (канон про локальные копии).

Долгоживущий демон (user-юнит permapark-tg-guard.service). Канон сторожей:

- ядро — брокер (tg_broker_client.watch), **своего Telethon и копии файла сессии
  нет**: один вход на аккаунт, один потребитель ключа (слово владельца 02.12).
  Образец portal-tg-guard.py этого канона ещё не знал (он держал копию сессии) —
  здесь сразу правильно.
- журнал ~/.local/state/permapark-tg/guard-journal.jsonl, меты-only:
  ts, id, topic, from, text_preview <= 200; без полных тел и секретов.
- wake: входящее от чужого (from != владелец) будит сессию с названием из юнита.
  Пустой from — это нераспознанный автор (кэш Telethon), а не служебное событие:
  такие тоже будят (дефект 16.12: сторож молчал на содержательные сообщения).
  (адрес зова — Environment, умолчаний в коде нет).
- fail-open: журнал пишется первым; wake — best-effort; недоступность брокера или
  сервера не роняет демон.
- read-only: send/edit/delete в коде нет.

Запуск: user-юнит permapark-tg-guard.service.
Проверка без группы: python3 permapark-tg-guard.py --probe-wake "текст".
"""
from __future__ import annotations

import base64
import json
import os
import signal
import sys
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import tg_broker_client as bc  # noqa: E402

# Профиль сторожа — из Environment юнита (default permapark, чтобы поведение
# PermaPark не менялось). Один скрипт на все группы: копии под каждую группу
# разошлись бы (канон про локальные копии).
PROFILE = os.environ.get("TG_GUARD_PROFILE", "permapark")
UNIT = os.environ.get("TG_GUARD_UNIT", "permapark-tg-guard.service")

try:
    import tg_profile as _tp  # noqa: E402
    _PROF = _tp.profile(PROFILE)
    CHAT_ID = str(_PROF.get("group_default") or "")
    # paths() принимает СЛОВАРЬ профиля (не имя): мимо — fallback не сработает
    _ENV_PATH, _SESSION_PATH, STATE_DIR = _tp.paths(_PROF)
except Exception:  # noqa: BLE001
    CHAT_ID = ""
    STATE_DIR = os.path.expanduser("~/.local/state/permapark-tg")

JOURNAL = os.path.join(STATE_DIR, "guard-journal.jsonl")
LASTID_FILE = os.path.join(STATE_DIR, "guard-last-id")
PREVIEW = 200
SERVICE_JSON = os.path.expanduser("~/.config/opencode/service.json")
OPENCODE_ENDPOINT = os.environ.get("OPENCODE_ENDPOINT", "http://127.0.0.1:49374")
OPENCODE_SERVICE_USER = os.environ.get("OPENCODE_SERVICE_USER", "opencode")
WAKE_TIMEOUT = 10.0


def _unit_env() -> dict[str, str]:
    """Environment своего юнита: CLI-проба должна видеть адрес зова без экспорта."""
    out: dict[str, str] = {}
    try:
        import subprocess
        r = subprocess.run(["systemctl", "--user", "show", UNIT,
                            "-p", "Environment", "--value"],
                           capture_output=True, text=True, timeout=5)
        text = r.stdout.strip()
        # формат: KEY=VAL KEY2="VAL WITH SPACE"
        import shlex
        for tok in shlex.split(text):
            if "=" in tok:
                k, v = tok.split("=", 1)
                out[k] = v
    except Exception:  # noqa: BLE001 — нет юнита/системы: работаем на env
        pass
    return out


_UNIT_ENV = _unit_env()
# Адрес зова: env → Environment юнита (канон «без умолчаний в коде» сохраняется:
# значение всё равно приходит из юнита, код лишь читает его для CLI-пробы).
WAKE_SID = os.environ.get("TG_WAKE_SESSION_ID") or _UNIT_ENV.get("TG_WAKE_SESSION_ID", "")
WAKE_TITLE = (os.environ.get("TG_WAKE_SESSION_TITLE")
              or _UNIT_ENV.get("TG_WAKE_SESSION_TITLE", ""))
# Владелец аккаунта: его сообщения не будим (он и так в курсе).
OWNER = os.environ.get("TG_OWNER_USER", "AllIsMaya")

_coord_sid: str | None = None


def journal_append(entry: dict) -> None:
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False)
    fd = os.open(JOURNAL, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def last_id() -> int:
    """Последний отражённый id: файл состояния, иначе хвост журнала.

    Файл нужен, потому что журнал ротируется/читается хвостом: при
    переподключении без него watch начинал с 0 и уже виденное писалось снова
    (дубли id 41/42/45 — заявка ЦУ 11.12).
    """
    try:
        with open(LASTID_FILE, encoding="utf-8") as f:
            v = int((f.read() or "0").strip() or 0)
            if v >= 0:
                return v
    except Exception:  # noqa: BLE001 — файла нет — берём журнал
        pass
    try:
        with open(JOURNAL, encoding="utf-8") as f:
            lines = f.readlines()[-2000:]
        ids = [json.loads(x).get("id") for x in lines if x.strip()]
        return max([i for i in ids if isinstance(i, int)], default=0)
    except Exception:  # noqa: BLE001
        return 0


def save_last_id(mid: int) -> None:
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        fd = os.open(LASTID_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(str(int(mid)))
    except Exception:  # noqa: BLE001 — вспомогательный файл
        pass


def _current_max_id() -> int:
    """Текущий максимум id в чате профиля (только read через брокер)."""
    try:
        res = bc.call("read", profile=PROFILE, target="chat", limit=5,
                      min_id=0, timeout=30)
        ids = [int(m.get("id", 0)) for m in (res.get("messages") or [])]
        return max(ids) if ids else 0
    except Exception:  # noqa: BLE001 — брокер недоступен: 0 => повторим на старте
        return 0


def seen_ids() -> set[int]:
    """id, уже отражённые в журнале (дедуп повторной доставки)."""
    out: set[int] = set()
    try:
        with open(JOURNAL, encoding="utf-8") as f:
            for line in f.readlines()[-5000:]:
                try:
                    mid = json.loads(line).get("id")
                    if isinstance(mid, int):
                        out.add(mid)
                except Exception:  # noqa: BLE001
                    continue
    except Exception:  # noqa: BLE001
        pass
    return out


def _service_token():
    try:
        with open(SERVICE_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001
        return None
    tok = data.get("password") if isinstance(data, dict) else None
    return tok if isinstance(tok, str) and tok else None


def _basic_auth(tok: str) -> str:
    raw = f"{OPENCODE_SERVICE_USER}:{tok}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def _resolve_session(tok: str) -> str | None:
    global _coord_sid
    if _coord_sid:
        return _coord_sid
    if not WAKE_TITLE:
        return None
    try:
        url = OPENCODE_ENDPOINT + "/api/session?limit=200"
        req = urllib.request.Request(url, headers={"Authorization": _basic_auth(tok)})
        with urllib.request.urlopen(req, timeout=WAKE_TIMEOUT) as r:
            data = json.loads(r.read())
        for s in data.get("data") or []:
            if isinstance(s, dict) and s.get("title") == WAKE_TITLE:
                _coord_sid = str(s.get("id") or "")
                return _coord_sid or None
    except Exception:  # noqa: BLE001 — fail-open
        return None
    return None



def dry_probe() -> dict:
    """Проверить всё, кроме POST: резолв сессии, токен, эндпоинт. Не будит."""
    res = {"probe": "dry", "resolve": "no", "auth": "no", "sid": None, "err": None}
    tok = _service_token()
    if not tok:
        res["err"] = "no service token"
        return res
    res["auth"] = "ok"
    sid = WAKE_SID or _resolve_session(tok)
    if not sid:
        res["err"] = f"session not found (title {WAKE_TITLE!r})"
        return res
    res["resolve"] = "ok"
    res["sid"] = sid
    try:
        req = urllib.request.Request(
            f"{OPENCODE_ENDPOINT}/api/session/{sid}",
            headers={"Authorization": _basic_auth(tok)})
        with urllib.request.urlopen(req, timeout=WAKE_TIMEOUT) as r:
            res["http"] = r.status
    except Exception as e:  # noqa: BLE001
        res["http"] = f"{type(e).__name__}"
        res["err"] = str(e)[:120]
    return res

def wake(row: dict) -> tuple[str, str]:
    """Разбудить сессию рабочей группы. Возвращает (status, err), не бросает."""
    global _coord_sid
    if not WAKE_SID and not WAKE_TITLE:
        return "skipped", "адрес зова не задан (Environment юнита)"
    chat = CHAT_ID or "?"
    text = (f"TG: новое сообщение в чате {chat} (профиль {PROFILE}, "
            f"id {row.get('id')}, топик {row.get('topic')}, от {row.get('from')}, "
            f"источник {row.get('source', 'stream')}). "
            f"Прочитай: профиль {PROFILE}, журнал {os.path.basename(JOURNAL)}.")
    last_err = ""
    for attempt in (1, 2):
        if attempt == 2:
            _coord_sid = None
        try:
            tok = _service_token()
            if not tok:
                return "failed", "no service token"
            sid = WAKE_SID or _resolve_session(tok)
            if not sid:
                return "failed", f"session not found (title {WAKE_TITLE!r})"
            req = urllib.request.Request(
                f"{OPENCODE_ENDPOINT}/api/session/{sid}/prompt",
                data=json.dumps({"text": text}).encode(),
                headers={"Authorization": _basic_auth(tok),
                         "Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(req, timeout=WAKE_TIMEOUT) as r:
                r.read()
            return "ok", ""
        except Exception as e:  # noqa: BLE001 — fail-open по дизайну
            last_err = f"{type(e).__name__}: {e}"
    return "failed", last_err


SEEN: set[int] = set()
REPEATS = {"n": 0}


def handle_row(row: dict, probe: bool = False, force_wake: bool = False) -> dict:
    """Одна обработка: журнал первым, wake best-effort.

    Пустое событие (id=None) — только аудит: будить нечего. Повторная
    доставка (id уже в журнале) — не пишем и не будим (иначе двойной wake).
    """
    mid = row.get("id")
    if isinstance(mid, int):
        if mid in SEEN and not probe:
            REPEATS["n"] += 1
            return {"id": mid, "skipped": "repeat", "wake": "skipped"}
        SEEN.add(mid)
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "id": row.get("id"),
        "topic": row.get("topic"),
        "from": row.get("from"),
        "date": row.get("date"),
        "text_preview": (row.get("text") or "")[:PREVIEW],
    }
    if probe:
        entry["probe"] = True
    out = bool(row.get("out"))
    sender = str(row.get("from") or "").strip()
    # будим по реальному сообщению: есть id, входящее (не out), и автор — либо
    # не владелец, либо не распознан (см. ниже). Явная CLI-проба (force_wake) —
    # осознанный тест зова, иначе зов становился непроверяемым: «зелёное там,
    # где не мерили» (ЦУ 11.12).
    is_probe = bool(probe) or sender == "probe"
    # Реальное входящее сообщение. Пустой автор — это НЕ служебное событие, а
    # нераспознанный автор (кэш Telethon в read/watch): дефект 16.12 — сторож
    # молчал на содержательные сообщения (id 82/85/94/97 в eva), потому что
    # требовал непустой sender. «Все сообщения по всем топикам» — так не работает:
    # при пустом авторе будим тоже (своё — out=True — по-прежнему молчим).
    stream_ok = (isinstance(row.get("id"), int) and row.get("id") > 0
                 and (not sender or sender != OWNER) and not is_probe)
    if not out and (force_wake or stream_ok):
        status, err = wake(row)
        entry["wake"] = status
        if err:
            entry["wake_err"] = err[:200]
    else:
        entry["wake"] = "skipped"
    try:
        journal_append(entry)
    except Exception as e:  # noqa: BLE001 — журнал не должен ронять демон
        sys.stderr.write(f"permapark-tg-guard: журнал не записан: {e!r}\n")
    return entry


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    probe_text = None
    wake_now = False
    if "--wake-now" in argv:
        wake_now = True
    if "--probe-wake" in argv:
        i = argv.index("--probe-wake")
        probe_text = argv[i + 1] if i + 1 < len(argv) else ""
    for flag, attr in (("--wake-title", "WAKE_TITLE"), ("--wake-sid", "WAKE_SID")):
        if flag in argv:
            j = argv.index(flag)
            if j + 1 < len(argv):
                globals()[attr] = argv[j + 1]
    if "--probe-null" in argv:
        entry = handle_row({"id": None, "topic": None, "from": None,
                            "date": None, "text": ""}, probe=True)
        print(json.dumps(entry, ensure_ascii=False))
        return 0
    if probe_text is not None and not wake_now:
        # DRY-RUN: всё проверяем, сессию не будим (пять проб разбудили WG зря —
        # правило «не мешать работе», ЦУ 11.12).
        res = dry_probe()
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "id": 0, "from": "probe", "text_preview": (probe_text or "probe")[:PREVIEW],
                 "probe": True, "wake": "skipped", "dry": res}
        try:
            journal_append(entry)
        except Exception:  # noqa: BLE001
            pass
        print(json.dumps(entry, ensure_ascii=False))
        return 0 if res.get("resolve") == "ok" and res.get("auth") == "ok" else 1
    if wake_now:
        # КОНТРОЛЬНЫЙ реальный зов — только по договорённости, помечается control:true
        row = {"id": 0, "topic": None, "from": "control", "date": None,
               "text": probe_text or "control wake"}
        entry = handle_row(row, probe=False, force_wake=True)
        entry["control"] = True
        print(json.dumps(entry, ensure_ascii=False))
        return 0 if entry.get("wake") == "ok" else 1

    stop = {"v": False}

    def _stop(*_a):  # noqa: ANN002
        stop["v"] = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    min_id = last_id()
    if min_id == 0:
        # Первый старт сторожа группы: метки ещё нет. Берём текущий максимум
        # чата — иначе первый же watch(id>0) залил бы историей всю переписку
        # (и будил бы сессию на каждое старое сообщение).
        min_id = _current_max_id()
        save_last_id(min_id)
        print(f"{PROFILE}-guard: первый старт — метка взята по факту "
              f"(min_id={min_id}), история не будит", flush=True)
    SEEN.update(seen_ids())
    print(f"permapark-tg-guard: старт, профиль {PROFILE}, min_id={min_id}, "
          f"журнал {JOURNAL}", flush=True)
    while not stop["v"]:
        try:
            # timeout=5 — «сердцебиение»: блокирующий recv иначе не даёт
            # выйти по SIGTERM, и systemd убивает процесс по таймауту.
            for ev in bc.watch(PROFILE, "chat", timeout=5, min_id=min_id):
                if stop["v"]:
                    break
                row = ev.get("row") or {}
                entry = handle_row(row)
                mid = entry.get("id")
                if isinstance(mid, int) and mid > min_id:
                    min_id = mid
                    save_last_id(mid)
                if entry.get("probe"):
                    continue
                print(f"permapark-tg-guard: id={mid} from={entry.get('from')} "
                      f"wake={entry.get('wake')}", flush=True)
        except TimeoutError:
            continue  # тишина в чате — норма, проверяем флаг остановки
        except Exception as e:  # noqa: BLE001 — брокер недоступен: fail-open
            sys.stderr.write(f"permapark-tg-guard: брокер: {e!r}; повтор через 5 с\n")
        if stop["v"]:
            break
        time.sleep(5)
    print("permapark-tg-guard: остановлен", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
