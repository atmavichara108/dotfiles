#!/usr/bin/env python3
"""lint_letter — линт письма Корабля перед отправкой (Р-090).

Проверяет (часть FAIL, часть WARN):
  FAIL:
    - type/from/to/ref/title присутствуют;
    - from/to — полные sessionID;
    - ref не пустой и уникален в журнале отправок (sent.jsonl);
    - номер мандата не занят и монотонен (только при явном объявлении);
    - заголовки СДЕЛАНО / ЗАБЛОКИРОВАНО / ЖДЁТ-ЗАБОТЫ присутствуют;
    - письмо с действием оканчивается продолжением работы.
  WARN:
    - sha256 в тексте без пути к файлу;
    - ссылки на локальные пути, которых нет на диске.

Выход: 0 — WARN допустимы; 2 — FAIL; 1 — ошибка использования.
Формат вывода — строки LINT PASS/WARN/FAIL.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

# Журналы — через env (изоляция тестов; боевой путь по умолчанию).
HOME = os.environ.get("SHIP_MAIL_HOME") or os.path.expanduser(
    "~/.local/share/ship-mail"
)
SENT_LOG = os.environ.get("SHIP_MAIL_SENT_LOG") or os.path.join(HOME, "sent.jsonl")
MANDATE_JOURNAL = os.environ.get("SHIP_MAIL_MANDATE_LOG") or os.path.join(
    HOME, "mandate-numbers.jsonl"
)
SID_RE = re.compile(r"^ses_[A-Za-z0-9]{12,}$")
SHA_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
PATH_RE = re.compile(r"(?<![\w.-])(?P<path>(?:~/|/)(?:[\w.-]+/)+[\w.-]*)")
# Репо-относительный путь (docs/reports/x.md, tools/a/b.py): без префикса репо
# получатель угадывает, о каком репозитории речь, и упирается в «файла нет».
# Расширение — только БУКВЫ 2–6 (дефект, названный ЦУ 2026-12-10): «…-3.5»,
# «V4.1-Flash», «x.1» — это имена моделей, а не файлы; цифровое «расширение»
# ловило их как пути и блокировало отправку писем с пинами.
REL_PATH_RE = re.compile(
    r"(?<![\w/~.-])(?P<rel>(?:[\w.-]+/)+[\w.-]*\.[A-Za-z]{2,6})(?![\w/])")
URL_RE = re.compile(r"\b[a-zA-Z][\w+.-]*://\S+")
CONTINUE_RE = re.compile(r"после выполнения[^\n]{0,80}продолж", re.IGNORECASE)
ACTION_RE = re.compile(r"(мандат|прошу|реализуй|исправь|нужно сделать|задача|диагности|докладывай|проверь|сделай)", re.IGNORECASE)
SECTION_PARTS = ("СДЕЛАНО", "ЗАБЛОКИРОВАНО", "ЖДЁТ")
# Регистрация номера — только явное объявление. Ссылка «Р-N» в теле не регистрация.
MANDATE_DECLARE_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:новый\s+)?(?:mandate[_\s-]*number|номер\s+мандата"
    r"|новый\s+мандат|mandate|мандат)\s*[:\-]\s*(?:№\s*)?Р?-?\s*(\d+)")


def _declared_mandate_number(text):
    m = MANDATE_DECLARE_RE.search(text or "")
    return m.group(1) if m else None


def _repo_roots() -> list:
    """Корни, в которых письмо может ссылаться на файл: текущий репо, волт,
    каталог проектов, дом. Нужны, чтобы отличать «путь без корня» от «файла нет».
    """
    roots = []
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            roots.append(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    roots.append(os.getcwd())
    vault = os.path.join(os.path.expanduser("~"), "Projects", "OpenCode-Vault")
    roots.append(vault)
    roots.append(os.path.join(os.path.expanduser("~"), "Projects"))
    roots.append(os.path.expanduser("~"))
    seen, uniq = set(), []
    for r in roots:
        if r and r not in seen and os.path.isdir(r):
            seen.add(r)
            uniq.append(r)
    return uniq


def _repo_root_for(rel: str) -> str:
    """Корень известного репо, в котором относительный путь «живёт».

    Сначала проверяем два первых сегмента (`docs/org`), затем первый: `docs`
    есть и в dotfiles, и в волте — подсказка должна вести в тот репо, где
    структура реально совпадает, иначе подсказка врёт.
    """
    parts = rel.split("/")
    roots = _repo_roots()
    if len(parts) >= 2:
        two = os.path.join(parts[0], parts[1])
        for root in roots:
            if os.path.isdir(os.path.join(root, two)):
                return root
    first = parts[0]
    if not first:
        return ""
    for root in roots:
        if os.path.isdir(os.path.join(root, first)):
            return root
    return ""


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _sent_rows(path):
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def _mandate_rows():
    if not os.path.exists(MANDATE_JOURNAL):
        return []
    out = []
    for line in open(MANDATE_JOURNAL, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def lint(args) -> int:
    warns: list[str] = []
    fails: list[str] = []

    if not args.type:
        fails.append("type пустой")
    if not args.title:
        fails.append("title пустой")
    if not args.ref:
        fails.append("ref пустой")
    if not args.from_:
        fails.append("from пустой")
    if not args.to:
        fails.append("to пустой")
    if args.from_ and not SID_RE.fullmatch(args.from_):
        fails.append("from не полный sessionID: %s" % args.from_)
    if args.to and not SID_RE.fullmatch(args.to):
        fails.append("to не полный sessionID: %s" % args.to)

    # Пустой ref не сверяем: он совпадал с записями без ref и давал ложные
    # «уже отправлен письмом <чужой id>» (дефект, названный ЦУ 2026-12-10).
    if args.ref:
        for row in _sent_rows(SENT_LOG):
            if row.get("ref") == args.ref:
                fails.append("ref %s уже отправлен письмом %s" % (args.ref, row.get("id")))

    body = _read(args.file) if args.file else sys.stdin.read()
    text = " ".join(body.split())

    for part in SECTION_PARTS:
        if part not in body:
            fails.append("нет раздела %s" % part)

    has_action = bool(ACTION_RE.search(text))
    if has_action or args.require_continue:
        if not CONTINUE_RE.search(text):
            fails.append("письмо с действием не оканчивается продолжением работы")
    # Номер мандата: регистрируется только явное объявление нового номера.
    num = _declared_mandate_number(text)
    if num:
        rows = _mandate_rows()
        same = [r for r in rows if str(r.get("number")) == num]
        if same:
            fails.append("номер мандата Р-%s уже занят письмом %s" % (num, same[0].get("id")))
        nums = [int(r["number"]) for r in rows if str(r.get("number", "")).isdigit()]
        if nums and int(num) <= max(nums):
            fails.append("номер мандата Р-%s не монотонен (максимум %d)" % (num, max(nums)))

    if SHA_RE.search(text):
        # sha256 без локального пути — только предупреждение, не блок
        if not re.search(r"(путь|file|файл)[^\n]{0,80}(/|~)", text):
            warns.append("sha256 без пути к существующему файлу — проверь evidence")

    scan_body = URL_RE.sub(lambda m: " " * len(m.group(0)), body)
    # Документированное исключение: цитата плохого пути для обсуждения
    # («пример: docs/x.md») не проверяется. Иначе о дефекте нельзя написать
    # письмо, не нарушив тот же гейт.
    skip_lines = {i for i, ln in enumerate(body.splitlines())
                  if re.search(r"(?i)\b(пример|example)\b", ln)}

    def _line_of(pos: int) -> int:
        return body.count("\n", 0, pos)

    for pm in PATH_RE.finditer(scan_body):
        if _line_of(pm.start()) in skip_lines:
            continue

        p = pm.group("path").rstrip(").,«»\"'")
        if p.startswith("~/"):
            p = os.path.expanduser(p)
        if pm.group("path").startswith("/home/rudra/Projects"):
            # ссылки в чужие проекты могут не существовать локально — предупреждение
            if not os.path.exists(p):
                warns.append("ссылка не найдена на диске: %s" % p)
        elif not os.path.exists(p):
            warns.append("ссылка не найдена на диске: %s" % p)

    # Путь без репозитория — не доказательство (дефект, названный ЦУ 2026-12-10):
    # получатель читает «docs/reports/x.md» как путь СВОЕГО репо и упирается в
    # «файла нет». Требуем явный корень репо; отказ, а не предупреждение.
    scan = URL_RE.sub(lambda m: " " * len(m.group(0)), body)
    for rm in REL_PATH_RE.finditer(scan):
        rel = rm.group("rel").rstrip(").,«»\"'")
        if _line_of(rm.start()) in skip_lines:
            continue
        # уже подписано корнем репо (~/..., /home/..., /абс)? тогда не наш случай
        start = rm.start("rel")
        prefix = scan[max(0, start - 3):start]
        if prefix.endswith(("~/", "/")):
            continue
        found = [(root, os.path.join(root, rel)) for root in _repo_roots()
                 if os.path.exists(os.path.join(root, rel))]
        if found:
            root, full = found[0]
            fails.append(
                "путь без репо: «%s» — есть в %s; пиши полный путь с корнем "
                "(например %s/%s), иначе получатель прочтёт его в своём "
                "репо и не найдёт" % (rel, full, root, rel))
        elif _repo_root_for(rel):
            # Первый сегмент — реальный каталог известного репо (docs/, tools/,
            # 01-Reference/): это явно попытка сослаться на свой файл, просто
            # без корня или с сокращением. Отказ, как и для найденного пути.
            hint_root = _repo_root_for(rel)
            fails.append(
                "путь без репо: «%s» — начинается с каталога репо %s, но целиком "
                "не найден; пиши полный путь с корнем (например %s/%s)"
                % (rel, hint_root, hint_root, rel))
        else:
            # Ни файла, ни знакомого каталога: имя модели, пример, ссылка на
            # внешний ресурс. Блокировать отправку нельзя — это не дефект пути.
            warns.append(
                "путь не проверяем: «%s» не найден ни в одном известном репо "
                "(если это ссылка на файл — укажи корень)" % rel)

    for w in warns:
        print("WARN lint-letter: %s" % w)
    for f in fails:
        print("FAIL lint-letter: %s" % f)

    if fails:
        print("LINT FAIL (%d fails, %d warns)" % (len(fails), len(warns)))
        return 2
    if warns:
        print("LINT WARN (%d warns)" % len(warns))
        return 0
    print("LINT PASS")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="lint_letter")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--file")
    src.add_argument("--stdin", action="store_true")
    ap.add_argument("--type", default="Letter")
    ap.add_argument("--title", default="letter")
    ap.add_argument("--ref", default="")
    ap.add_argument("--from", dest="from_", default="")
    ap.add_argument("--to", default="")
    ap.add_argument("--require-continue", action="store_true")
    a = ap.parse_args()
    return lint(a)


if __name__ == "__main__":
    raise SystemExit(main())
