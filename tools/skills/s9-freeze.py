#!/usr/bin/env python3
"""s9-freeze — «номер на месте» ≠ «под номером тот же текст».

Нужен, когда документ перестраивают (разделение §9/§10): при переносе пункта
номер может остаться, а текст под ним съехать на соседний. `grep -c "^7\\."`
такое не поймает, а читатель попадёт в чужое правило (требование ЦУ 10.12,
шестой критерий приёмки).

Как работает:
  snapshot  — снимает отпечатки пунктов: номер → sha256 нормализованного текста
              (в stdout; с --base PATH — сразу в файл);
  verify    — сверяет файл с базой и называет три вида поломки:
               * номер пропал;
               * номер остался, текст другой (изменён/съехал);
               * текст существует, но под другим номером (перенос без сохранения).

Нормализация: схлопнутые пробелы, без пустых строк — чтобы перенос строк при
редактуре не давал ложный FAIL, а перестановка абзацев давала.

Коды возврата: 0 — база держится; 4 — есть поломка (протокол §9 п.7: приговор
меняет код возврата); 3 — нет файла/базы.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

ITEM = re.compile(r"^(\d+[а-я]?)\.\s+\*\*(.+?)\*\*", re.M | re.S)
SECTION = re.compile(r"^##\s*(\d+)\.", re.M)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def section_text(text: str, number: int) -> str:
    """Только нужный раздел: иначе нумерация 1..5 из соседних разделов
    перетирает пункты §9 (у них те же номера)."""
    marks = list(SECTION.finditer(text))
    for i, m in enumerate(marks):
        if m.group(1) == str(number):
            start = m.start()
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            return text[start:end]
    return ""


def items(text: str, number: int = 9) -> dict:
    """Номер → отпечаток текста пункта (до следующего пункта того же вида)."""
    out = {}
    text = section_text(text, number)
    if not text:
        return out
    marks = list(ITEM.finditer(text))
    for i, m in enumerate(marks):
        num = m.group(1)
        start = m.start()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[start:end]
        out[num] = {
            "head": normalize(m.group(2))[:80],
            "sha": hashlib.sha256(normalize(body).encode("utf-8")).hexdigest()[:16],
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Заморозка номеров пунктов протокола")
    ap.add_argument("mode", choices=["snapshot", "verify"])
    ap.add_argument("--file", required=True, help="файл протокола")
    ap.add_argument(
        "--base",
        help="snapshot: писать базу в этот файл (иначе — в stdout); "
             "verify: файл базы, снятой ранее",
    )
    a = ap.parse_args()

    if not os.path.isfile(a.file):
        print(f"нет файла: {a.file}", file=sys.stderr)
        return 3
    cur = items(open(a.file, encoding="utf-8").read())

    if a.mode == "snapshot":
        payload = json.dumps(cur, ensure_ascii=False, indent=1, sort_keys=True)
        if a.base:
            # ЦУ 10.12: «snapshot --base» обязан писать файл, а не делать вид.
            # Молча проигнорированный аргумент — это ложь интерфейса.
            with open(a.base, "w", encoding="utf-8") as fh:
                fh.write(payload + "\n")
            print(f"база записана: {a.base} ({len(cur)} пунктов)")
        else:
            print(payload)
            print("# база не сохранена: перенаправьте вывод или укажите --base PATH",
                  file=sys.stderr)
        return 0

    if not a.base or not os.path.isfile(a.base):
        print(f"нет базы: {a.base}", file=sys.stderr)
        return 3
    base = json.load(open(a.base, encoding="utf-8"))

    problems = []
    for num, b in base.items():
        c = cur.get(num)
        if c is None:
            problems.append(f"номер {num} пропал (был «{b['head']}»)")
        elif c["sha"] != b["sha"]:
            # текст под тем же номером другой — ищем, куда он уехал
            moved = [n for n, v in cur.items() if v["sha"] == b["sha"]]
            where = f", тот же текст теперь под номером {moved[0]}" if moved else ""
            problems.append(
                f"номер {num} остался, текст ДРУГОЙ: было «{b['head']}», "
                f"стало «{c['head']}»{where}"
            )
    if problems:
        print("СВЕРКА НОМЕРОВ: поломка")
        for p in problems:
            print(f"  СБОЙ {p}")
        print("  ссылки на §9 стали ложными — разделение не принимать")
        return 4
    print(f"СВЕРКА НОМЕРОВ: OK — {len(base)} пунктов, номера и тексты совпадают")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
