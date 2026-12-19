#!/usr/bin/env python3
"""goal-dispatch — внешний долговечный диспетчер goal-loop.

Спека: docs/specs/goal-loop-dispatcher.md (канон интервала — 120с).

Гарантия: незакрытая цель не исчезает молча. Каждая цель приходит в явное
состояние DONE / BLOCKED / STOPPED / ORPHAN / PAUSED либо в видимое
RETRY-PENDING с записью попытки. Диспетчер только читает цель
(~/.local/state/opencode/goals/ses_*.json) и НИКОГДА не дописывает её.

Использование:
  dispatch.py once [--dry-run] [--max-wakes N] [--max-attempts N] [--stale-days D]
  dispatch.py status
  dispatch.py watchdog
  dispatch.py incident --reason "..."
"""
import argparse
import calendar
import fcntl
import glob
import importlib.util
import json
import os
import sys
import time
import urllib.request

STATE_DIR = os.environ.get("GOAL_STATE_DIR") or os.path.expanduser(
    "~/.local/state/opencode")
GOALS_DIR = os.path.join(STATE_DIR, "goals")
DISPATCH_DIR = os.environ.get("DISPATCH_STATE_DIR") or os.path.join(
    STATE_DIR, "goal-dispatch")
STATE_FILE = os.path.join(DISPATCH_DIR, "state.json")
JOURNAL = os.path.join(DISPATCH_DIR, "journal.jsonl")
LOCK_FILE = os.path.join(DISPATCH_DIR, "lock")
INCIDENTS_DIR = os.path.join(STATE_DIR, "incidents")
WAKE_PY = os.environ.get("WAKE_PY") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "ship-mail", "wake.py")
ENDPOINT = os.environ.get("OPENCODE_ENDPOINT", "http://127.0.0.1:49374")
SERVICE_JSON = os.environ.get("OPENCODE_SERVICE_JSON") or os.path.expanduser(
    "~/.config/opencode/service.json")

INTERVAL = int(os.environ.get("GOAL_DISPATCH_INTERVAL", "120"))
BACKOFF_BASE = int(os.environ.get("GOAL_DISPATCH_BACKOFF_BASE", "120"))
BACKOFF_MAX = int(os.environ.get("GOAL_DISPATCH_BACKOFF_MAX", "3600"))
DEFAULT_MAX_ATTEMPTS = 24
DEFAULT_STALE_DAYS = 7
DEFAULT_MAX_WAKES = 3
WATCHDOG_FACTOR = 3

# Терминальные состояния: без зова, пока цель не изменилась.
TERMINAL = ("DONE", "BLOCKED", "STOPPED", "ORPHAN", "ORPHAN-STALE", "PAUSED")

RESUME_TEXT = (
    "[goal-dispatch] Цель не закрыта, ход остановлен. Продолжай канон /loop: "
    "python3 ~/dotfiles/tools/goal/goal.py next (пункт в работу до начала, "
    "закрытие только с evidence), финал — goal.py marker. "
    "Не начинай новую цель. Продолжать нельзя — goal.py item block с причиной."
)

_WAKE = None


def _wake():
    """Модуль wake.py — единый источник ENDPOINT/авторизации/предпроверки."""
    global _WAKE
    if _WAKE is None:
        spec = importlib.util.spec_from_file_location("dispatch_wake", WAKE_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.ENDPOINT = ENDPOINT
        mod.SERVICE_JSON = SERVICE_JSON
        _WAKE = mod
    return _WAKE


def journal(row):
    row = dict(row)
    row.setdefault("ts", int(time.time()))
    os.makedirs(DISPATCH_DIR, exist_ok=True)
    with open(JOURNAL, "a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def load_state():
    try:
        d = json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        d = {}
    if not isinstance(d, dict):
        d = {}
    d.setdefault("version", 1)
    d.setdefault("sessions", {})
    return d


def save_state(st):
    os.makedirs(DISPATCH_DIR, exist_ok=True)
    tmp = STATE_FILE + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_FILE)


def _ts(iso):
    if not iso:
        return 0
    try:
        return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    except Exception:  # noqa: BLE001
        return 0


def backoff(n):
    return min(BACKOFF_BASE * (2 ** max(0, n - 1)), BACKOFF_MAX)


def send_prompt(sid):
    """POST /api/session/<sid>/prompt. -> 0 ok / 1 fail (причина в журнал)."""
    w = _wake()
    req = urllib.request.Request(
        f"{w.ENDPOINT}/api/session/{sid}/prompt",
        data=json.dumps({"text": RESUME_TEXT}).encode(),
        headers=w.headers(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    except Exception as e:  # noqa: BLE001
        journal({"event": "wake-failed", "sid": sid,
                 "reason": type(e).__name__})
        return 1
    journal({"event": "wake-ok", "sid": sid, "text_len": len(RESUME_TEXT)})
    return 0


def _lock():
    os.makedirs(DISPATCH_DIR, exist_ok=True)
    f = open(LOCK_FILE, "w", encoding="utf-8")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def decide(goal, sid, entry, now, args):
    """Решение по цели без сетевых вызовов.

    -> (state, reason, mode) где mode: 'terminal' | 'wait' | 'check-session'.
    """
    status = goal.get("status") or "active"
    if status == "paused":
        return "PAUSED", "goal paused", "terminal"
    if status == "done":
        return "DONE", "goal status done", "terminal"
    if status == "dropped":
        return "STOPPED", "goal dropped: " + str(goal.get("close_reason") or "")[:160], "terminal"
    items = goal.get("items") or []
    if items and all(it.get("status") == "done" for it in items):
        return "DONE", f"all {len(items)} items done", "terminal"
    blocked = [it for it in items if it.get("status") == "blocked"]
    if blocked:
        b = blocked[0]
        return "BLOCKED", (f"item {b.get('id')} blocked: "
                           f"{str(b.get('reason') or b.get('text') or '')[:160]}"), "terminal"
    upd = _ts(goal.get("updated_at"))
    if upd and (now - upd) > args.stale_days * 86400:
        return "ORPHAN-STALE", f"goal not updated for {(now - upd) // 86400}d", "terminal"
    if int(entry.get("attempts", 0)) >= args.max_attempts:
        return "STOPPED", f"attempt budget exhausted ({args.max_attempts})", "terminal"
    if now < int(entry.get("next_attempt_ts", 0)):
        return "RETRY-PENDING", f"backoff until +{int(entry['next_attempt_ts']) - now}s", "wait"
    return "RETRY-PENDING", "due", "check-session"


def run_once(args):
    now = int(time.time())
    lock = None if args.dry_run else _lock()
    if not args.dry_run and lock is None:
        journal({"event": "skip", "reason": "already running"})
        print("goal-dispatch: already running (lock held) — проход пропущен")
        return 0
    try:
        st = load_state()
        sessions = st["sessions"]
        results = []
        wakes = 0
        files = sorted(glob.glob(os.path.join(GOALS_DIR, "ses_*.json")))
        for path in files:
            sid = os.path.basename(path)[:-5]
            try:
                goal = json.load(open(path, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                journal({"event": "goal-unreadable", "sid": sid})
                continue
            if not isinstance(goal, dict):
                continue
            entry = sessions.setdefault(sid, {})
            upd = _ts(goal.get("updated_at"))
            # Прогресс: цель обновилась после последнего зова — счётчики сброшены.
            if upd and upd > int(entry.get("last_prompt_ts", 0)):
                entry["attempts"] = 0
                entry["failures"] = 0
                entry["next_attempt_ts"] = 0
            state, reason, mode = decide(goal, sid, entry, now, args)
            if mode == "check-session":
                w = _wake()
                ok, preason, _d = w.preflight(sid)
                if not ok:
                    if "HTTP 404" in preason:
                        state, reason = "ORPHAN", "session not alive (HTTP 404)"
                    elif "busy" in preason:
                        state, reason = "BUSY", preason
                    else:
                        entry["failures"] = int(entry.get("failures", 0)) + 1
                        state = "RETRY-PENDING"
                        reason = f"preflight api: {preason}"
                        entry["next_attempt_ts"] = now + backoff(entry["failures"])
                elif args.dry_run:
                    reason = "would-resume (dry-run)"
                elif wakes >= args.max_wakes:
                    state, reason = "RETRY-PENDING", "deferred (max-wakes)"
                else:
                    rc = send_prompt(sid)
                    if rc == 0:
                        entry["attempts"] = int(entry.get("attempts", 0)) + 1
                        entry["last_prompt_ts"] = now
                        entry["next_attempt_ts"] = now + backoff(entry["attempts"])
                        state, reason = "RETRY-PENDING", "resumed"
                        wakes += 1
                    else:
                        entry["failures"] = int(entry.get("failures", 0)) + 1
                        state = "RETRY-PENDING"
                        reason = "wake failed"
                        entry["next_attempt_ts"] = now + backoff(entry["failures"])
            changed = entry.get("state") != state
            entry["state"] = state
            entry["reason"] = reason
            if changed:
                entry["changed_ts"] = now
                journal({"event": "state", "sid": sid, "state": state,
                         "reason": reason, "attempts": int(entry.get("attempts", 0))})
            results.append((sid, state, reason, changed))
        if not args.dry_run:
            st["heartbeat_ts"] = now
            st["interval"] = INTERVAL
            save_state(st)
            for sid, state, reason, changed in results:
                if changed or state not in TERMINAL:
                    print(f"  {sid}  {state:<13} {reason}")
        else:
            for sid, state, reason, changed in results:
                print(f"  {sid}  {state:<13} {reason}")
        return 0
    finally:
        if lock is not None:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            finally:
                lock.close()


def cmd_status(_args):
    st = load_state()
    hb = int(st.get("heartbeat_ts", 0))
    age = int(time.time()) - hb if hb else -1
    print(f"goal-dispatch: heartbeat {age}s назад (канон интервала {INTERVAL}s)")
    for sid, e in sorted(st.get("sessions", {}).items()):
        if not e.get("state"):
            continue
        print(f"  {sid}  {e.get('state'):<13} attempts={e.get('attempts', 0)}  "
              f"{e.get('reason', '')[:80]}")
    return 0


def cmd_watchdog(_args):
    st = load_state()
    hb = int(st.get("heartbeat_ts", 0))
    now = int(time.time())
    limit = INTERVAL * WATCHDOG_FACTOR
    if not hb:
        journal({"event": "watchdog", "reason": "no heartbeat"})
        print("goal-dispatch watchdog: heartbeat отсутствует — диспетчер не бегал")
        return 1
    age = now - hb
    if age > limit:
        journal({"event": "watchdog", "age": age, "limit": limit})
        print(f"goal-dispatch watchdog: МОЛЧИТ {age}s > {limit}s")
        return 1
    print(f"goal-dispatch watchdog: OK ({age}s)")
    return 0


def cmd_incident(args):
    os.makedirs(INCIDENTS_DIR, exist_ok=True)
    ts = int(time.time())
    path = os.path.join(INCIDENTS_DIR, f"goal-dispatch-{ts}.json")
    row = {"class": "goal-dispatch-fail", "ts": ts, "reason": args.reason,
           "source": "goal-dispatch-fail.service"}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(row, f, ensure_ascii=False)
        f.write("\n")
    journal({"event": "incident", "reason": args.reason})
    print(f"goal-dispatch: инцидент записан {path}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="dispatch.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("once", help="один проход по всем целям")
    o.add_argument("--dry-run", action="store_true",
                   help="решения без зовов и без записи состояния")
    o.add_argument("--max-wakes", type=int, default=DEFAULT_MAX_WAKES)
    o.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS)
    o.add_argument("--stale-days", type=int, default=DEFAULT_STALE_DAYS)
    o.set_defaults(func=run_once)
    s = sub.add_parser("status", help="таблица состояний")
    s.set_defaults(func=cmd_status)
    w = sub.add_parser("watchdog", help="свежесть heartbeat диспетчера")
    w.set_defaults(func=cmd_watchdog)
    i = sub.add_parser("incident", help="записать инцидент отказа сервиса")
    i.add_argument("--reason", default="goal-dispatch.service failed")
    i.set_defaults(func=cmd_incident)
    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
