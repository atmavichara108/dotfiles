#!/usr/bin/env python3
"""resource-watch — сторож ресурсов: порог 85% на / и /home, уведомление владельцу.

Итог диагностики Корабля 2026-12-08 (docs/reports/2026-12-08-ship-diagnostic.md):
корневой диск достиг 94% и это обнаружилось случайно — у контура не было
прибора «заполнение». Слово владельца 2026-12-09 («ты молодец, делай все что
предлагаешь») — мандат на сторожа.

Что делает:
  - читает заполнение filesystem'ов (по умолчанию / и /home) через os.statvfs;
  - при пересечении порога (по умолчанию 85%) — уведомление (notify-send) и
    запись в журнал resource-watch.jsonl;
  - дедупликация: повторное уведомление только при новом пересечении порога или
    не чаще RATCHET_HOURS (по умолчанию 6ч), чтобы не спамить каждые 30 минут.

Запуск: systemd-юнит resource-watch.service (таймер resource-watch.timer, 30мин)
или вручную:
  python3 resource-watch.py                 # один проход
  python3 resource-watch.py --threshold 90  # свой порог
  python3 resource-watch.py --no-notify     # без уведомления (для проб/теста)
Код возврата: 0 — проход выполнен (в т.ч. при превышении порога: это не сбой
сторожа, а его работа); 2 — ошибка чтения ФС.
"""
import argparse
import json
import os
import subprocess
import sys
import time

STATE_DIR = os.path.expanduser("~/.local/state/opencode/resource-watch")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
JOURNAL = os.path.join(STATE_DIR, "resource-watch.jsonl")
DEFAULT_MOUNTS = ["/", "/home"]
DEFAULT_THRESHOLD = 85.0
RATCHET_HOURS = 6.0


def statvfs_percent(path: str) -> float:
    st = os.statvfs(path)
    total = st.f_blocks * st.f_frsize
    if total == 0:
        return 0.0
    free = st.f_bavail * st.f_frsize
    return round((total - free) / total * 100.0, 1)


def notify(title: str, body: str) -> bool:
    try:
        subprocess.run(
            ["notify-send", "-u", "critical", title, body],
            timeout=10, check=False,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def append_journal(record: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(JOURNAL, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="сторож заполнения дисков")
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    ap.add_argument("--mounts", nargs="*", default=DEFAULT_MOUNTS)
    ap.add_argument("--no-notify", action="store_true",
                    help="не слать уведомление (пробный прогон/тест)")
    args = ap.parse_args()

    now = time.time()
    state = load_state()
    prev = state.get("levels", {})
    last_notify = float(state.get("last_notify_ts", 0))
    ratchet_sec = RATCHET_HOURS * 3600.0

    levels = {}
    breaches = []
    for mount in args.mounts:
        try:
            pct = statvfs_percent(mount)
        except OSError as e:
            print(f"ERROR {mount}: {e}", file=sys.stderr)
            return 2
        levels[mount] = pct
        breached = pct >= args.threshold
        was = prev.get(mount, 0.0) >= args.threshold
        print(f"{'АЛАРМ' if breached else 'ok  '} {mount}: {pct}% "
              f"(порог {args.threshold}%)")
        if breached and (not was or now - last_notify >= ratchet_sec):
            breaches.append((mount, pct, not was))

    record = {
        "ts": int(now),
        "threshold": args.threshold,
        "levels": levels,
        # breached — ФАКТ превышения (виден всегда), notified — кого реально
        # уведомили в этот прогон. Раньше в breaches попадали только уведомлённые,
        # и запись с 'breaches: []' при 92% читалась как «превышений нет»
        # (дефект наблюдаемости, замечен 13.12 при разборе диска).
        "breached": [m for m, p in levels.items() if p >= args.threshold],
        "notified": [m for m, _, _ in breaches],
    }
    append_journal(record)

    if breaches:
        fresh = [f"{m} {p}%" for m, p, is_fresh in breaches if is_fresh]
        stale = [f"{m} {p}%" for m, p, is_fresh in breaches if not is_fresh]
        parts = []
        if fresh:
            parts.append("новый аларм: " + ", ".join(fresh))
        if stale:
            parts.append("продолжается: " + ", ".join(stale))
        body = "; ".join(parts) + f" (порог {args.threshold}%)"
        print(f"АЛАРМ {body}")
        if not args.no_notify:
            ok = notify("Сторож ресурсов: диск заполняется", body)
            if not ok:
                print("warn: notify-send не сработал", file=sys.stderr)
        last_notify = now

    save_state({"levels": levels, "last_notify_ts": last_notify,
                "threshold": args.threshold})
    return 0


if __name__ == "__main__":
    sys.exit(main())