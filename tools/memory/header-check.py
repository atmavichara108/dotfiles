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
TS_RE = re.compile(r"^timestamp:[ \t]*(20\d{2}-\d{2}-\d{2})[ \t]*$", re.M)
TS_LINE_RE = re.compile(r"^timestamp:.*$", re.M)
FM_RE = re.compile(r"^---\n.*?\n---\n", re.S)


def split(text):
    """(frontmatter, body)"""
    m = FM_RE.match(text)
    if not m:
        return "", text
    return m.group(0), text[m.end():]


def body_last_date(text):
    _, body = split(text)
    today = datetime.date.today().isoformat()
    dates = [date for date in DATE_RE.findall(body)
             if date <= today and valid_date(date)]
    return max(dates) if dates else None


def valid_date(value):
    try:
        datetime.date.fromisoformat(value)
        return True
    except ValueError:
        return False


def header_date(text):
    m = TS_RE.search(split(text)[0])
    value = m.group(1) if m else None
    return value if value and valid_date(value) else None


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
        today = datetime.date.today().isoformat()
        if not head:
            drift.append((name, head, last or today))
        elif head > today:
            drift.append((name, head, today))
        elif last and head < last:
            drift.append((name, head, last))
    return total, drift


def fix(directory):
    changed = []
    failed = []
    for name, head, last in scan(directory)[1]:
        path = os.path.join(directory, name)
        text = open(path, encoding="utf-8").read()
        updated = set_header_date(text, last)
        if updated is None:
            failed.append((name, "нет YAML frontmatter"))
            continue
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(updated)
        changed.append((name, head, last))
    return changed, failed


def git(repo, *args):
    p = subprocess.run(["git", "-C", repo] + list(args),
                       capture_output=True, text=True)
    return p.returncode, p.stdout


def staged_target(old, new):
    """Дата новой записи либо дата правки; будущие упоминания — не дата правки."""
    today = datetime.date.today().isoformat()
    old_header = header_date(old)
    old_dates = set(DATE_RE.findall(split(old)[1]))
    new_dates = set(DATE_RE.findall(split(new)[1])) - old_dates
    candidates = [date for date in new_dates
                  if date <= today and valid_date(date)
                  and (not old_header or date > old_header)]
    return max(candidates) if candidates else today


def set_header_date(text, target):
    """Set timestamp in an existing frontmatter; return None if there is none."""
    fm, body = split(text)
    if not fm:
        return None
    if TS_LINE_RE.search(fm):
        return TS_LINE_RE.sub(f"timestamp: {target}", fm, count=1) + body
    closing = fm.rfind("\n---\n")
    if closing < 0:
        return None
    return fm[:closing + 1] + f"timestamp: {target}\n" + fm[closing + 1:] + body


def staged_problems(repo):
    """[(path, staged_header, target)] по staged-диффу; None — не git-репо."""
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
        new_header = header_date(new)
        target = staged_target(old, new)
        today = datetime.date.today().isoformat()
        # Дата правки может быть новее даты добавленной записи, но не будущей.
        if not new_header or not target <= new_header <= today:
            problems.append((path, new_header, target))
    return problems


FIX_HINT = ("{prog} --fix --staged && git add {paths}")


def staged(repo, strict):
    problems = staged_problems(repo)
    if problems is None:
        print(f"header-check: {repo} не git-репозиторий — пропуск")
        return 0
    if not problems:
        return 0
    fixable = []
    unfixable = []
    for path, head, target in problems:
        rc, staged_text = git(repo, "show", f":{path}")
        if rc == 0 and not split(staged_text)[0]:
            unfixable.append(path)
        else:
            fixable.append(path)
        print(f"header-check: тело изменено, timestamp не обновлён: {path}"
              f" (шапка {head or '—'}, требуемая дата {target})")
    if fixable:
        # Готовые команды исправления: человек должен нажать, а не искать доку.
        print("header-check: исправление: "
              + FIX_HINT.format(prog=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                  "header-check.py"),
                                paths=" ".join(fixable)))
    if unfixable:
        print("header-check: автоисправление невозможно без YAML frontmatter: "
              + ", ".join(unfixable))
        print("header-check: добавьте frontmatter и `timestamp:` вручную")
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
    fixed = []
    for path, head, target in problems:
        rc, new = git(repo, "show", f":{path}")
        if rc != 0:
            continue
        # Цель уже вычислена проверкой из тех же HEAD и index, а не из новой шапки.
        updated = set_header_date(new, target)  # берём staged-версию: она уйдёт в коммит
        if updated is None:
            print(f"header-check: не удалось исправить {path}: нет YAML frontmatter")
            continue
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(updated)
        git(repo, "add", "--", path)
        fixed.append((path, head, target, "дата новой записи либо дата правки"))
    for path, head, target, why in fixed:
        print(f"  {path}: timestamp {head or '—'} → {target}  ({why})")
    print(f"подтянуто шапок: {len(fixed)}")
    return 0 if len(fixed) == len(problems) else 1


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
        changed, failed = fix(a.dir)
        for name, head, last in changed:
            print(f"  {name}: timestamp {head} → {last}")
        for name, reason in failed:
            print(f"  {name}: не исправлен — {reason}")
        print(f"подтянуто шапок: {len(changed)}")
        return 0 if not failed else 1
    total, drift = scan(a.dir)
    for name, head, last in drift:
        if not head:
            detail = f"timestamp отсутствует; требуемая дата {last}"
        elif head > datetime.date.today().isoformat():
            detail = f"timestamp в будущем ({head}); требуемая дата не позже {last}"
        else:
            detail = f"timestamp {head} < дата записи {last}"
        print(f"  {name}: {detail}")
    print(f"проверено {total} файлов, отстают {len(drift)}")
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
