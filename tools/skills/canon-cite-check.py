#!/usr/bin/env python3
"""canon-cite-check — канон ссылается на номер, реестр знает, что под ним.

Класс дефекта (10.12.2026): в `AGENTS.md` появился блок «Р-122», а в реестре
решений `Р-122` уже занят другим решением (пропуски Р-063/Р-095, 23.11).
Ссылка с номером при этом выглядит правильной — и ведёт на чужое правило.

Что проверяет (только проверяемое, без догадок):
  1. каждый номер, на который ссылается канон, ЕСТЬ в реестре;
  2. ни один номер не заведён в реестре дважды (две записи с одним номером);
  3. печатает карту «ссылка → строка реестра», чтобы человек увидел, ТО ЖЕ это
     правило или чужое. Семантику прибор не судит — и это проверено, а не
     отговорка: эвристика «общие значимые слова» прогнана на 12 живых ссылках и
     дала 5 подозрений, из которых 3 — нормальные упоминания в прозе. Ложное
     красное хуже отсутствия проверки (10.12), поэтому смысл остаётся за человеком,
     а прибор отвечает только за наличие и дубли.

Коды: 0 — все ссылки разрешаются и дублей нет; 4 — есть висячая ссылка или
дубль (протокол §9 п.7: приговор меняет код возврата); 3 — нет файла.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys

REF = re.compile(r"Р-(\d{3})")
# Заголовок записи реестра: «- **Р-122 (2026-11-23)** — …»
ENTRY = re.compile(r"^-\s+\*\*Р-(\d{3})\b", re.M)


def sha12(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:12]
    except OSError:
        return "?"


def canon_refs(text: str) -> dict:
    """Номер → список строк канона, где он упомянут (для читаемой карты)."""
    out: dict = {}
    for i, line in enumerate(text.splitlines(), 1):
        for m in REF.finditer(line):
            out.setdefault(m.group(1), []).append(i)
    return out


def registry_entries(text: str) -> dict:
    """Номер → (строка, первая фраза записи). Дубли видны по списку строк."""
    out: dict = {}
    marks = list(ENTRY.finditer(text))
    for i, m in enumerate(marks):
        num = m.group(1)
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = " ".join(text[m.start():end].split())
        out.setdefault(num, []).append((text[: m.start()].count("\n") + 1, body[:120]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Проверка ссылок канона на реестр решений")
    ap.add_argument("--canon", required=True, help="файл с канонами (AGENTS.md)")
    ap.add_argument("--registry", required=True, help="реестр решений")
    ap.add_argument("--max-map", type=int, default=12, help="сколько строк карты печатать")
    a = ap.parse_args()

    for p in (a.canon, a.registry):
        if not os.path.isfile(p):
            print(f"нет файла: {p}", file=sys.stderr)
            return 3

    canon = open(a.canon, encoding="utf-8").read()
    reg = open(a.registry, encoding="utf-8").read()
    refs = canon_refs(canon)
    entries = registry_entries(reg)

    print("ПРОВЕРКА ССЫЛОК КАНОНА")
    print(f"  канон:    {a.canon} sha256={sha12(a.canon)}")
    print(f"  реестр:   {a.registry} sha256={sha12(a.registry)}")
    print(f"  ссылок в каноне: {len(refs)} | записей в реестре: {sum(len(v) for v in entries.values())}")

    missing = [n for n in sorted(refs) if n not in entries]
    dupes = {n: v for n, v in entries.items() if len(v) > 1}

    print("\n  КАРТА «ссылка → запись реестра» (смысл сверяет человек):")
    for n in sorted(refs)[: a.max_map]:
        lines = ",".join(str(x) for x in refs[n][:3])
        if n in entries:
            ln, head = entries[n][0]
            mark = "ДУБЛЬ" if len(entries[n]) > 1 else "     "
            print(f"    {mark} Р-{n}: канон стр.{lines} → реестр стр.{ln}: {head[:90]}")
        else:
            print(f"    СБОЙ Р-{n}: канон стр.{lines} → В РЕЕСТРЕ НЕТ")

    print("\n  ИТОГ:")
    if missing:
        print(f"    СБОЙ висячих ссылок: {len(missing)} — {', '.join('Р-' + n for n in missing)}")
    if dupes:
        for n, v in sorted(dupes.items()):
            print(f"    СБОЙ номер Р-{n} заведён {len(v)} раз: строки {[x[0] for x in v]}")
    if missing or dupes:
        print("    ссылка с таким номером ведёт не туда, куда заявлено — канон брать нельзя")
        print("    оговорка: совпадение СМЫСЛА прибор не проверяет, только наличие и дубли")
        return 4
    print("    OK все ссылки разрешаются, дублей номеров нет")
    print("    оговорка: совпадение СМЫСЛА прибор не проверяет, только наличие и дубли")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
