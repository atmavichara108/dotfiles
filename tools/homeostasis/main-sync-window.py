#!/usr/bin/env python3
"""main-sync-window — критерий окна для перехода checkout dotfiles на актуальную
ветку (решение ЦУ cu-ack-ic-fnd0043-1226, Р-140-серия веточных находок КРК).

Критерий ЦУ: не более 1 активной сессии (или нет пишущих в dotfiles) И ни одной
записи в дереве dotfiles за 15 минут. Прибор читает факты и даёт вердикт:

    main-sync-window.py            # OK — окно есть / NO — окна нет + причины
    main-sync-window.py --json     # машинный вывод для сторожей

Не меняет ничего: read-only. Исполнитель перехода — план из письма ЦУ:
tree-cop stash-foreign `pre-main-sync-20261226` → switch -c task/main-sync-… →
возврат чужого → полный прогон приборов.
"""
import argparse
import json
import os
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
DOTFILES = os.path.join(HOME, "dotfiles")
VAULT = os.path.join(HOME, "Projects", "OpenCode-Vault")
# Цель проверки: --repo dotfiles (умолч.) | --repo vault
REPO_DIR = DOTFILES
OPENCODE = "opencode"
IDLE_MIN = 30          # «активная сессия» = обновлялась раньше N минут назад
QUIET_MIN = 15         # в дереве dotfiles не должно быть записей за N минут
EXCLUDE = (".git", "__pycache__")


def active_sessions():
    """Сессии ЭТОГО проекта (cwd=репо): у волта и dotfiles свои сессии —
    чужие проекты не держат окно."""
    out = []
    try:
        r = subprocess.run([OPENCODE, "session", "list", "-n", "200",
                            "--format", "json"], cwd=REPO_DIR,
                           capture_output=True, text=True, timeout=60)
        data = json.loads(r.stdout) if r.returncode == 0 else []
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return out
    now = time.time() * 1000
    for s in data if isinstance(data, list) else []:
        age_min = (now - (s.get("updated") or 0)) / 60000.0
        if age_min <= IDLE_MIN:
            out.append({"sid": s.get("id", ""), "title": s.get("title", ""),
                        "age_min": round(age_min, 1)})
    return out


# runtime-записи (таймеры/сторожа пишут постоянно, не агенты) — окно не держат.
RUNTIME_SKIP = ("control-plane/telemetry/", "control-plane/audit-log.jsonl",
                "control-plane/live-model-catalog.json")
RUNTIME_SUFFIX = (".session", ".session-journal", ".pyc", ".log")


def recent_writes():
    out = []
    now = time.time()
    for root, dirs, files in os.walk(REPO_DIR):
        dirs[:] = [d for d in dirs if d not in EXCLUDE]
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), REPO_DIR)
            p = os.path.join(root, f)
            if rel.startswith(RUNTIME_SKIP) or rel.endswith(RUNTIME_SUFFIX):
                continue
            try:
                if now - os.path.getmtime(p) <= QUIET_MIN * 60:
                    out.append(rel)
            except OSError:
                continue
    return out


def SITE(p):
    return os.path.basename(p)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--repo", choices=["dotfiles", "vault"], default="dotfiles")
    a = ap.parse_args()
    global REPO_DIR
    REPO_DIR = DOTFILES if a.repo == "dotfiles" else VAULT

    sessions = active_sessions()
    others = [s for s in sessions
              if not s["sid"].endswith(os.environ.get("SELF_SID", "@none@"))]
    writes = recent_writes()
    ok = (len(sessions) <= 1 or not writes) and not writes

    res = {
        "window": ok,
        "active_sessions": sessions,
        "recent_writes": writes[:20],
        "recent_writes_total": len(writes),
        "criterion": (f"<=1 активная сессия (или нет пишущих) и 0 записей "
                      f"в дереве за {QUIET_MIN} мин"),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if ok else 1
    print(f"ОКНО {SITE(REPO_DIR)}: {'ЕСТЬ' if ok else 'НЕТ'} — {res['criterion']}")
    print(f"активные сессии (<{IDLE_MIN} мин): {len(sessions)}")
    for s in sessions:
        print(f"  {s['sid'][-8:]} · {s['title']} · {s['age_min']} мин назад")
    print(f"записи в дереве за {QUIET_MIN} мин: {res['recent_writes_total']}")
    for w in writes[:10]:
        print(f"  {w}")
    if not ok:
        print("переход сейчас запрещён (решение ЦУ) — проверь прибор позже")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())