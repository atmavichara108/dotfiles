#!/usr/bin/env python3
"""branch-guard — один каталог, одна ветка в момент времени (общий слой).

Источник: перенесён из PermaPark (tools/branch-guard.py, оставлен там).
Обобщение: репозиторий задаётся --repo (по умолчанию — текущий каталог или
BRANCH_GUARD_REPO) и lock берётся из его .git (проверено на волте).

Зачем: несколько сессий работают в одном каталоге; смена ветки одной сессией
уводит дерево из-под другой, и правки теряются. Замок — договорённость внутри
проекта: делает конфликт видимым ДО переключения. Плагин tree-hygiene читает
тот же файл .git/pp-branch.lock и отказывает чужому `git switch`.

TTL (заявка ЦУ 17.12, addendum СБ): замок, оставленный мёртвой сессией,
не запирает каталог навсегда. Возраст замка (ts) старше TTL (по умолчанию
24 ч, env BRANCH_GUARD_TTL_HOURS) — замок считается протухшим: acquire/release
его перехватывают с явной строкой, tree-hygiene его игнорирует с логом.

Использование:
  branch-guard.py [--repo PATH] status
  branch-guard.py [--repo PATH] acquire <ветка> [--as <sid>] [--create]
  branch-guard.py [--repo PATH] release [--as <sid>]

Коды возврата: 0 — ок; 2 — отказ (ветка занята живым владельцем / нет ветки /
дерево грязное и нужен switch); 1 — ошибка использования.
"""
import argparse
import json
import os
import subprocess
import sys
import time

DEFAULT_REPO = os.environ.get("BRANCH_GUARD_REPO") or os.getcwd()
TTL_HOURS = float(os.environ.get("BRANCH_GUARD_TTL_HOURS", "24") or 24)


def git(repo, *args, check=False):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit("branch-guard: git %s: %s" % (" ".join(args), r.stderr.strip()))
    return r


def resolve_repo(path):
    top = git(path, "rev-parse", "--show-toplevel")
    return top.stdout.strip() or os.path.abspath(path)


def lock_path(repo):
    r = git(repo, "rev-parse", "--absolute-git-dir")
    gd = r.stdout.strip()
    if not gd:
        gd = os.path.join(repo, ".git")
    return os.path.join(gd, "pp-branch.lock")


def read_lock(repo):
    p = lock_path(repo)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"session": "?", "branch": "?", "ts": 0}


def write_lock(repo, data):
    os.makedirs(os.path.dirname(lock_path(repo)), exist_ok=True)
    with open(lock_path(repo), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def lock_age_sec(lock):
    try:
        ts = float(lock.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return time.time() - ts


def lock_stale(lock):
    """Протух ли замок: возраст старше TTL."""
    age = lock_age_sec(lock)
    return age is not None and age > TTL_HOURS * 3600


def tree_dirty(repo):
    r = git(repo, "status", "--porcelain")
    return bool([ln for ln in r.stdout.splitlines() if ln.strip()])


def current_branch(repo):
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def cmd_status(args):
    repo = args.repo
    cur = current_branch(repo)
    lock = read_lock(repo)
    print("репо: %s" % repo)
    print("текущая ветка: %s" % cur)
    print("дерево: %s" % ("грязное" if tree_dirty(repo) else "чистое"))
    if lock:
        age = lock_age_sec(lock)
        age_txt = ("%d мин" % (age // 60)) if age is not None else "?"
        state = "ПРОТУХ (старше TTL %g ч)" % TTL_HOURS if lock_stale(lock) else "живой"
        print("замок: ветку %s держит %s (с %s), возраст %s — %s"
              % (lock.get("branch"), lock.get("session"), lock.get("at", "?"), age_txt, state))
    else:
        print("замок: свободен")
    return 0


def cmd_acquire(args):
    repo = args.repo
    sid = args.as_ or os.environ.get("OPENCODE_SESSION_ID", "?")
    lock = read_lock(repo)
    if lock and lock.get("session") not in (sid, "?"):
        if lock_stale(lock):
            print("branch-guard: замок %s с %s протух (старше TTL %g ч) — перехват"
                  % (lock.get("session"), lock.get("at", "?"), TTL_HOURS))
        else:
            print("branch-guard: отказ — ветку %s держит %s с %s"
                  % (lock.get("branch"), lock.get("session"), lock.get("at", "?")))
            print("Освободить: branch-guard.py release --as <sid> (владелец замка)")
            return 2
    branches = git(repo, "branch", "--list", args.branch).stdout.strip()
    cur = current_branch(repo)
    if not branches:
        if not args.create:
            print("branch-guard: отказ — ветки %s нет (создать: --create)" % args.branch)
            return 2
        if tree_dirty(repo):
            print("branch-guard: отказ — дерево грязное (нужно переключение и создание)")
            return 2
        git(repo, "switch", "-c", args.branch, check=True)
    elif cur != args.branch:
        if tree_dirty(repo):
            print("branch-guard: отказ — дерево грязное, переключение невозможно")
            print("Закоммить свой сюжет или именованный stash: git stash push -m \"<кто и что>\" -- <пути>")
            return 2
        r = git(repo, "switch", args.branch)
        if r.returncode != 0:
            print("branch-guard: git switch не удался: %s" % r.stderr.strip())
            return 2
    # Ветка уже та — переключения нет, чистота дерева не требуется:
    # замок = договорённость о владении веткой, а не проверка дерева.
    write_lock(repo, {"session": sid, "branch": args.branch,
                      "at": time.strftime("%Y-%m-%d %H:%M:%S"), "ts": time.time()})
    print("branch-guard: ветка %s занята %s" % (args.branch, sid))
    return 0


def cmd_release(args):
    repo = args.repo
    sid = args.as_ or os.environ.get("OPENCODE_SESSION_ID", "?")
    lock = read_lock(repo)
    if not lock:
        print("branch-guard: замка нет")
        return 0
    if lock.get("session") not in (sid, "?"):
        if lock_stale(lock):
            print("branch-guard: замок %s протух (старше TTL %g ч) — снимаю"
                  % (lock.get("session"), TTL_HOURS))
        else:
            print("branch-guard: отказ — замок чужой (%s); чужой живой замок не снимаем"
                  % lock.get("session"))
            return 2
    os.unlink(lock_path(repo))
    print("branch-guard: замок снят (%s)" % sid)
    return 0


def main():
    ap = argparse.ArgumentParser(description="branch-guard (общий слой)")
    ap.add_argument("--repo", default=None, help="путь к репозиторию (по умолчанию cwd)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    a = sub.add_parser("acquire")
    a.add_argument("branch")
    a.add_argument("--as", dest="as_")
    a.add_argument("--create", action="store_true")
    r = sub.add_parser("release")
    r.add_argument("--as", dest="as_")
    args = ap.parse_args()
    args.repo = resolve_repo(args.repo or DEFAULT_REPO)
    return {"status": cmd_status, "acquire": cmd_acquire,
            "release": cmd_release}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
