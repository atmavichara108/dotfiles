#!/usr/bin/env python3
"""header-check — шапка файла памяти не должна отставать от тела.

Дефект 09.12 (ЦУ): `04-Memory/active-context.md` имел `timestamp: 2026-10-15`,
изменён 07.12 — шапка врала на два месяца. Для поиска это ложная свежесть.

Режимы:
  scan [--dir PATH]            список файлов, где шапка отстаёт от последней
                               даты в теле; код 1, если есть расхождения
  --staged [--repo PATH] [--strict]
                               проверить staged-дифф: шапка должна содержать
                               актуальную дату правки тела. По умолчанию WARN,
                               --strict — код 1
  --fix [--staged] [--dir PATH]
                               подтянуть `timestamp` к последней дате в теле
                               (описание не трогаем: это смысл, не дата).
                               С --staged правит только staged-файлы и
                               пере-staged их — это команда из сообщения гейта

Границы: содержимое памяти не переписывается; правится только `timestamp`.
"""
import argparse
import datetime
import os
import re
import subprocess
import sys

DEFAULT_DIR = os.path.expanduser("~/Projects/OpenCode-Vault/04-Memory")
DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")
TS_RE = re.compile(r"^timestamp:\s*(20\d{2}-\d{2}-\d{2})", re.M)
FM_RE = re.compile(r"^---\n.*?\n---\n", re.S)


def split(text):
    """(frontmatter, body)"""
    m = FM_RE.match(text)
    if not m:
        return "", text
    return m.group(0), text[m.end():]


def body_last_date(text):
    _, body = split(text)
    dates = DATE_RE.findall(body)
    return max(dates) if dates else None


def header_date(text):
    m = TS_RE.search(split(text)[0])
    return m.group(1) if m else None


def scan(directory):
    drift = []
    total = 0
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(directory, name)
        try:
            text = open(path, encoding="utf-8").read()
        except OSError:
            continue
        total += 1
        head, last = header_date(text), body_last_date(text)
        if head and last and head < last:
            drift.append((name, head, last))
    return total, drift


def fix(directory):
    changed = []
    for name, head, last in scan(directory)[1]:
        path = os.path.join(directory, name)
        text = open(path, encoding="utf-8").read()
        fm, body = split(text)
        new_fm = TS_RE.sub(f"timestamp: {last}", fm, count=1)
        open(path, "w", encoding="utf-8").write(new_fm + body)
        changed.append((name, head, last))
    return changed


def git(repo, *args):
    p = subprocess.run(["git", "-C", repo] + list(args),
                       capture_output=True, text=True)
    return p.returncode, p.stdout


def staged_problems(repo):
    """[(path, old_header, подсказка_даты)] по staged-диффу; None — не git-репо."""
    rc, out = git(repo, "diff", "--cached", "--name-only")
    if rc != 0:
        return None
    problems = []
    for path in [x.strip() for x in out.splitlines() if x.strip()]:
        if "/04-Memory/" not in f"/{path}" or not path.endswith(".md"):
            continue
        rc_old, old = git(repo, "show", f"HEAD:{path}")
        rc_new, new = git(repo, "show", f":{path}")
        if rc_old != 0 or rc_new != 0:
            continue  # новый/удалённый файл — не судим
        _, body_old = split(old)
        _, body_new = split(new)
        if body_old == body_new:
            continue
        old_header = header_date(old)
        new_header = header_date(new)
        last = body_last_date(new)
        today = datetime.date.today().isoformat()
        # timestamp has date precision. If a body is edited on the same day as
        # the previous edit, an unchanged header already equals the required
        # edit date; demanding a textual change is impossible without lying
        # (e.g. writing tomorrow). A newer date in the body still takes priority.
        expected = last if last and (not old_header or last > old_header) else today
        if new_header != expected:
            problems.append((path, new_header, last))
    return problems


FIX_HINT = ("{prog} --fix --staged && git add {paths}")


def staged(repo, strict):
    problems = staged_problems(repo)
    if problems is None:
        print(f"header-check: {repo} не git-репозиторий — пропуск")
        return 0
    if not problems:
        return 0
    for path, head, last in problems:
        print(f"header-check: тело изменено, timestamp не обновлён: {path}"
              f" (шапка {head or '—'}, последняя дата тела {last or '—'})")
    # Готовые команды исправления: человек должен нажать, а не искать доку.
    print("header-check: исправление: "
          + FIX_HINT.format(prog=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              "header-check.py"),
                            paths=" ".join(p for p, _, _ in problems)))
    print("header-check: либо вручную — подтяни `timestamp:` в шапке к дате последней записи тела")
    if strict:
        print("header-check: FAIL (--strict) — шапка отстала от тела")
        return 1
    print("header-check: WARN — шапка отстала от тела (чужую ветку не валим)")
    return 0


def staged_fix(repo):
    """Подтянуть timestamp в staged-файлах к последней дате их staged-тела и пере-staged."""
    problems = staged_problems(repo)
    if problems is None:
        print(f"header-check: {repo} не git-репозиторий — пропуск")
        return 0
    if not problems:
        print("header-check: staged-шапки согласованы, править нечего")
        return 0
    today = datetime.date.today().isoformat()
    fixed = []
    for path, head, last in problems:
        rc, new = git(repo, "show", f":{path}")
        if rc != 0:
            continue
        # Тело без новой даты (правка текста, не новая запись): ставим дату правки —
        # иначе у гейта нет однозначного выхода, и его начнут обходить.
        target = last if (last and (not head or last > head)) else today
        fm, body = split(new)          # берём staged-версию: она и уйдёт в коммит
        new_fm = TS_RE.sub(f"timestamp: {target}", fm, count=1)
        if new_fm == fm:
            continue
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(new_fm + body)
        git(repo, "add", "--", path)
        fixed.append((path, head, target, "дата последней записи тела"
                      if target == last else "новой даты в теле нет — дата правки"))
    for path, head, target, why in fixed:
        print(f"  {path}: timestamp {head or '—'} → {target}  ({why})")
    print(f"подтянуто шапок: {len(fixed)}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--repo", default=os.path.expanduser("~/Projects/OpenCode-Vault"))
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()

    if a.staged:
        if a.fix:
            return staged_fix(a.repo)
        return staged(a.repo, a.strict)
    if a.fix:
        changed = fix(a.dir)
        for name, head, last in changed:
            print(f"  {name}: timestamp {head} → {last}")
        print(f"подтянуто шапок: {len(changed)}")
        return 0
    total, drift = scan(a.dir)
    for name, head, last in drift:
        print(f"  {name}: шапка {head} < тело {last}")
    print(f"проверено {total} файлов, отстают {len(drift)}")
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
