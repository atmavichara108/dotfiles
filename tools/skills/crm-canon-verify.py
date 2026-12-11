#!/usr/bin/env python3
"""crm-canon-verify — гейты скилла crm-canon (G1–G5).

Скилл фиксирует ПОВЕДЕНИЕ контура, а не цифры конкретной установки. Проверяем
ровно это, по одному гейту на свойство (канон §9 п.7: приговор меняет код).

G1 секреты: в файлах скилла нет значений ключей/паролей/токенов.
G2 состояние→действие: у каждой рутины раздела 5 есть три шага:
   проверка состояния, действие, сверка.
G3 ссылки: каждая ссылка «справочник §N» разрешается в файле справочника.
G4 версия: source.sha256 скилла совпадает с фактическим sha256 справочника.
G5 границы инстанса: в каноне нет адресов/портов/имён конкретного инстанса.

Коды: 0 — все гейты PASS; 4 — есть FAIL (паспорт печатается, rc меняется);
3 — нет файла скилла или справочника.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys

# Префиксы провайдеров, которые реально встречаются у нас и контрагентов.
# Каждый шаблон обязан иметь свой негатив (мандат ЦУ 11.12: гейт без негатива —
# правка «на глаз»).
SECRET_PAT = [
    re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9/+_\-]{8,}"),
    re.compile(r"\b(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"),
    re.compile(r"\b[0-9a-f]{40,}\b"),                                   # длинные hex
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                 # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),                          # Google API key
    re.compile(r"\bAQVN[A-Za-z0-9_\-]{30,}\b"),                         # Yandex Cloud key
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),  # JWT
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),                     # GitHub fine-grained
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b"),                       # GitLab PAT
]
ROUTINE = re.compile(r"^\*\*5\.\d+ .+?\*\*$", re.M)
STEP_STATE = re.compile(r"(?i)проверка состояния")
STEP_ACTION = re.compile(r"(?i)действие")
STEP_VERIFY = re.compile(r"(?i)сверка")
# Оба порядка упоминания: «справочник §N» и «§N справочника» (замечание УАС 11.12:
# гейт не должен молчать там, где ссылка есть, просто написана наоборот).
REF = re.compile(r"(?:справочник\s*§\s*(\d+)|§\s*(\d+)\s+справочника)")
INSTANCE = [
    re.compile(r"127\.0\.0\.1"),
    re.compile(r"localhost:\d+"),
    re.compile(r":\b(8099|8090|8088|18099)\b"),
    re.compile(r"recruiting-crm|permapark-crm"),
]


def sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    fm = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^(\w+):\s*(.+)$", line)
        if m:
            fm[m.group(1)] = m.group(2).strip()
    return fm


def main() -> int:
    ap = argparse.ArgumentParser(description="Гейты скилла crm-canon")
    ap.add_argument("--skill", default=os.path.expanduser(
        "~/dotfiles/opencode-global/.config/opencode/skills/crm-canon/SKILL.md"))
    ap.add_argument("--handbook", default=os.path.expanduser(
        "~/Projects/recruiting-hr/docs/dev/crm-handbook.md"))
    a = ap.parse_args()

    for p in (a.skill, a.handbook):
        if not os.path.isfile(p):
            print(f"нет файла: {p}", file=sys.stderr)
            return 3

    text = open(a.skill, encoding="utf-8").read()
    fm = frontmatter(text)
    hb_text = open(a.handbook, encoding="utf-8").read()
    hb_sha = sha256(a.handbook)
    results = []

    # G1 — секреты в каталоге скилла
    hits = []
    root = os.path.dirname(a.skill)
    # Границы обхода (замечание УАС З3): только текстовые артефакты скилла и
    # файлы до 1 МБ. Иначе положенный рядом дамп/лог заставит гейт висеть вместо
    # приговора — «проверка без границ» дороже отсутствия проверки.
    SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".tar", ".pdf"}
    MAX_BYTES = 1_000_000
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(dirpath, name)
            if os.path.splitext(name)[1].lower() in SKIP_EXT:
                continue
            try:
                if os.path.getsize(p) > MAX_BYTES:
                    continue
            except OSError:
                continue
            try:
                body = open(p, encoding="utf-8").read()
            except (OSError, UnicodeDecodeError):
                continue
            # Пин версии источника — не секрет: 64-hex из строки `sha256:` не считаем.
            body = re.sub(r"(?m)^\s*sha256:\s*[0-9a-f]{64}\s*$", "", body)
            for pat in SECRET_PAT:
                for m in pat.finditer(body):
                    line = body[: m.start()].count("\n") + 1
                    hits.append(f"{os.path.relpath(p, root)}:{line}")
    results.append(("G1 секреты", not hits,
                    "значений нет" if not hits else "найдено: " + ", ".join(hits[:5])))

    # G2 — у каждой рутины три шага
    marks = list(ROUTINE.finditer(text))
    broken = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        block = text[m.start():end]
        miss = [n for n, pat in (("проверка", STEP_STATE), ("действие", STEP_ACTION),
                                 ("сверка", STEP_VERIFY)) if not pat.search(block)]
        if miss:
            broken.append(f"{m.group(0)[:40]} — нет: {', '.join(miss)}")
    ok2 = bool(marks) and not broken
    results.append(("G2 состояние→действие", ok2,
                    f"рутин {len(marks)}, все трёхшаговые" if ok2 else
                    (f"рутин {len(marks)}; " + "; ".join(broken[:4]) if marks else "рутин не найдено")))

    # G3 — ссылки на разделы справочника разрешаются
    refs = sorted({int(a) for a, b in REF.findall(text) if a} |
                    {int(b) for a, b in REF.findall(text) if b})
    headings = {int(n) for n in re.findall(r"^##\s+(\d+)\.", hb_text, re.M)}
    missing = [n for n in refs if n not in headings]
    ok3 = not missing
    results.append(("G3 ссылки", ok3,
                    f"ссылок {len(refs)}, все разрешаются" if ok3 else
                    f"нет разделов: {missing}"))

    # G4 — пин версии справочника
    pin = (fm.get("sha256") or "").strip()
    # frontmatter вложенный (source.sha256) читаем отдельно
    m_pin = re.search(r"^\s+sha256:\s*([0-9a-f]{64})\s*$", text[:2000], re.M)
    pin = m_pin.group(1) if m_pin else pin
    ok4 = pin == hb_sha
    results.append(("G4 версия", ok4,
                    f"пин совпал: {hb_sha[:12]}…" if ok4 else f"пин {pin[:12] or 'НЕТ'} ≠ факт {hb_sha[:12]}"))

    # G5 — границы инстанса
    inst = []
    for pat in INSTANCE:
        for m in pat.finditer(text):
            line = text[: m.start()].count("\n") + 1
            inst.append(f"стр.{line}: {m.group(0)}")
    results.append(("G5 границы", not inst,
                    "адресов/портов инстанса нет" if not inst else "найдено: " + ", ".join(inst[:5])))

    print("ГЕЙТЫ СКИЛЛА crm-canon")
    print(f"  скилл:    {a.skill} sha256={sha256(a.skill)[:12]}")
    print(f"  справочник: {a.handbook} sha256={hb_sha[:12]}")
    failed = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'} {name:26} {detail}")
        failed += 0 if ok else 1
    print(f"  ИТОГ: {'PASS — скилл укреплён и привязан к версии источника' if not failed else f'FAIL — {failed} из {len(results)} гейтов'}")
    return 4 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
