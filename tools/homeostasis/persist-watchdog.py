#!/usr/bin/env python3
"""persist-watchdog — страховка Р-105 вне OpenCode (слой 2 persist-guard).

Скан: все сессии с persist-журналом (~/.local/state/opencode/live-state) плюс
живые сессии `opencode session list` (корни /tmp/opencode, ~, ~/Projects/*).
Живая = updated раньше ALIVE_H часов. У живых с устаревшей (>STALE_MIN) или
отсутствующей записью persist — автозапись note (metadata-only, same text
как у плагина persist-guard) + notify-send + строка журнала.

Ловит то, что плагин не накрыл: другие клиенты, падения сессии, субагентов.
Себя не дублирует с плагином: автозапись идемпотентна по свежести — кто первый
освежил, второй молчит.

    persist-watchdog.py              # dry-run: показать, ничего не писать
    persist-watchdog.py --apply      # писать автозаписи
    persist-watchdog.py --sid <sid>  # только одна сессия (тест)

Журнал: ~/.local/state/opencode/persist-watchdog/journal.jsonl
"""
import argparse
import json
import os
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
PERSIST = os.path.join(HOME, "dotfiles", "tools", "ship-mail", "persist.py")
LIVE_STATE = os.path.join(HOME, ".local", "state", "opencode", "live-state")
WATCHDOG_DIR = os.path.join(HOME, ".local", "state", "opencode", "persist-watchdog")
OPENCODE = "opencode"
ROOTS = ["/tmp/opencode", HOME, os.path.join(HOME, "Projects")]
ALIVE_H = 2          # сессия живая, если updated раньше N часов назад
STALE_MIN = 15       # тот же порог, что у persist.py (сверка, не дублирование)


def journal(row):
    try:
        os.makedirs(WATCHDOG_DIR, exist_ok=True)
        with open(os.path.join(WATCHDOG_DIR, "journal.jsonl"), "a",
                  encoding="utf-8") as f:
            f.write(json.dumps({**row, "ts": time.strftime(
                "%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"watchdog: журнал не записан: {e}", file=sys.stderr)


def notify(msg):
    try:
        subprocess.run(["notify-send", "persist-watchdog", msg], timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def persist_check(sid):
    try:
        p = subprocess.run([sys.executable, PERSIST, "check", "--sid", sid],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return 0, ""  # прибор недоступен — не караем
    return p.returncode, (p.stdout or "").strip()


def persist_write(sid, text):
    try:
        p = subprocess.run([sys.executable, PERSIST, "write", "--sid", sid,
                            "--kind", "note", "--ref", "persist-watchdog-auto",
                            "--text", text], capture_output=True, text=True,
                           timeout=30)
        return p.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def sessions_alive():
    """{sid: directory} живых сессий по всем корням (session list)."""
    out = {}
    for root in ROOTS:
        if not os.path.isdir(root):
            continue
        try:
            r = subprocess.run([OPENCODE, "session", "list", "-n", "200",
                                "--format", "json"], cwd=root,
                               capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode != 0:
            continue
        try:
            data = json.loads(r.stdout)
        except json.JSONDecodeError:
            continue
        for s in data if isinstance(data, list) else []:
            sid = s.get("id") or ""
            updated = (s.get("updated") or 0) / 1000.0
            if sid and (time.time() - updated) <= ALIVE_H * 3600:
                out[sid] = s.get("directory") or root
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true",
                    help="писать автозаписи (по умолчанию dry-run)")
    ap.add_argument("--sid", help="проверить только эту сессию (тест)")
    a = ap.parse_args()

    alive = sessions_alive()
    if a.sid:
        alive = {a.sid: alive.get(a.sid, "?")} if a.sid in alive or True else {}

    now = time.time()
    hits = []
    # 1) сессии с persist-журналом
    if os.path.isdir(LIVE_STATE):
        for sid in sorted(os.listdir(LIVE_STATE)):
            if a.sid and sid != a.sid:
                continue
            if not sid.startswith("ses_"):
                continue
            rc, detail = persist_check(sid)
            if rc == 0:
                continue
            if sid not in alive:
                continue  # мёртвая/закрытая — не пингуем
            hits.append((sid, detail, alive.get(sid)))
    # 2) живые сессии вообще без persist-записей
    for sid, directory in sorted(alive.items()):
        if a.sid and sid != a.sid:
            continue
        if not os.path.isdir(os.path.join(LIVE_STATE, sid)):
            hits.append((sid, "persist-записей нет", directory))

    if not hits:
        print("watchdog: устаревших живых сессий нет")
        return 0

    mode = "apply" if a.apply else "dry-run"
    for sid, detail, directory in hits:
        print(f"{mode}: {sid} ({directory}) — {detail}")
        if not a.apply:
            continue
        text = ("AUTO persist-watchdog: живая сессия без свежей записи на диск "
                f"({detail}). Автозапись метаданных, контент не пишется. "
                f"Восстановление: persist.py bootstrap --sid {sid}")
        if persist_write(sid, text):
            journal({"action": "auto-note", "sid": sid, "directory": directory,
                     "detail": detail})
            notify(f"{sid[-8:]}: ход без записи — автоснимок сделан (watchdog)")
        else:
            journal({"action": "auto-note-failed", "sid": sid,
                     "detail": detail})
    return 0


if __name__ == "__main__":
    sys.exit(main())