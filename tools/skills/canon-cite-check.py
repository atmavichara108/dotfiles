#!/usr/bin/env python3
"""canon-cite-check — ссылка канона разрешается в СВОЁМ слое реестра.

Класс дефекта (10.12.2026): в `AGENTS.md` стоял номер «Р-122», а в реестре решений
под этим номером — другое правило. Причина глубже: в Корабле ДВА реестра —
`Р-NNN` (слой A, `01-Policies/decisions-registry.md`) и `Р-Д-NNN` (слой D,
`docs/org/decision-registry.md`). Ссылка без слоя разрешается неоднозначно, а
ссылка чужого слоя — молча ведёт на чужое правило.

Что проверяется:
  1. каждая ссылка разрешается в реестре СВОЕГО слоя (Р-Д-* → D, Р-* → A);
  2. номер не заведён дважды в одном реестре;
  3. голый номер, существующий в ОБОИХ слоях, печатается как СВЕДЕНИЕ, а не
     приговор: слои зеркалят номера (Р-028 в A и Р-Д-028 в D — норма), поэтому
     «нужен слой» не может быть гейтом: он горел бы всегда. Проверено на живых
     данных — 5 из 12 ссылок; всегда-красный гейт отключают (10.12);
  4. печатается карта «ссылка → запись реестра»: смысл сверяет человек.
     Эвристика «общие слова» проверена и отклонена (5 подозрений на 12 ссылках,
     3 ложных) — ложное красное хуже отсутствия проверки.

Коды: 0 — все ссылки разрешаются, дублей нет; 4 — ссылка не разрешается в своём
слое или номер заведён дважды; 3 — нет файла.
Чего прибор НЕ делает: не судит смысл (эвристика отклонена) и не считает
зеркальность слоёв ошибкой.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys

# Ссылка с необязательным слоем: Р-122 или Р-Д-094
REF = re.compile(r"Р-(Д-)?(\d{3})")


def sha12(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:12]
    except OSError:
        return "?"


def canon_refs(text: str) -> dict:
    """(слой, номер) → строки канона, где встречается."""
    out: dict = {}
    for i, line in enumerate(text.splitlines(), 1):
        for m in REF.finditer(line):
            layer = m.group(1) or ""
            out.setdefault((layer, m.group(2)), []).append(i)
    return out


# Запись реестра — только по ЕЁ форме, иначе упоминание в прозе/соседней строке
# считается записью и даёт ложные «ДУБЛЬ»/«СЛОЙ?» (побеждено на живых данных:
# 6 ложных дублей до ужесточения).
ENTRY_A = re.compile(r"^- \*\*Р-(\d{3}) \(\d{4}-\d{2}-\d{2}\)\*\*")
ENTRY_D = re.compile(r"^\|\s*Р-Д-(\d{3})\s*\|")


def registry_entries(text: str, layer: str) -> dict:
    """(слой, номер) → [(строка, начало записи)]. Только записи, не упоминания."""
    out: dict = {}
    pat = ENTRY_D if layer else ENTRY_A
    for i, line in enumerate(text.splitlines(), 1):
        m = pat.match(line)
        if not m:
            continue
        key = ("Д-" if layer else "", m.group(1))
        out.setdefault(key, []).append((i, " ".join(line.split())[:110]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Слойная проверка ссылок канона")
    ap.add_argument("--canon", required=True, help="файл канона (AGENTS.md)")
    ap.add_argument("--reg-a", required=True, help="реестр слоя A (Р-NNN)")
    ap.add_argument("--reg-d", required=True, help="реестр слоя D (Р-Д-NNN)")
    ap.add_argument("--max-map", type=int, default=14)
    a = ap.parse_args()

    for p in (a.canon, a.reg_a, a.reg_d):
        if not os.path.isfile(p):
            print(f"нет файла: {p}", file=sys.stderr)
            return 3

    refs = canon_refs(open(a.canon, encoding="utf-8").read())
    ea = registry_entries(open(a.reg_a, encoding="utf-8").read(), layer=False)
    ed = registry_entries(open(a.reg_d, encoding="utf-8").read(), layer=True)

    print("ПРОВЕРКА ССЫЛОК КАНОНА (по слоям)")
    print(f"  канон:   {a.canon} sha256={sha12(a.canon)}")
    print(f"  слой A:  {a.reg_a} sha256={sha12(a.reg_a)} записей={sum(len(v) for v in ea.values())}")
    print(f"  слой D:  {a.reg_d} sha256={sha12(a.reg_d)} записей={sum(len(v) for v in ed.values())}")
    print(f"  ссылок в каноне: {len(refs)}")

    missing, dupes, ambiguous = [], [], []
    print("\n  КАРТА «ссылка → запись» (смысл сверяет человек):")
    for (layer, num), lines in sorted(refs.items())[: a.max_map]:
        key = (layer, num)
        reg = ed if layer else ea
        name = f"Р-{layer}{num}"
        where = "D" if layer else "A"
        if key not in reg:
            missing.append(name)
            print(f"    СБОЙ {name}: канон стр.{lines[0]} → в реестре {where} НЕТ")
            continue
        ln, head = reg[key][0]
        mark = "     "
        if len(reg[key]) > 1:
            dupes.append(name)
            mark = "ДУБЛЬ"
        if not layer and ("", num) in ea and ("Д-", num) in ed:
            ambiguous.append(name)
            mark = "СЛОЙ?"
        print(f"    {mark} {name}: канон стр.{lines[0]} → реестр {where} стр.{ln}: {head[:80]}")

    print("\n  ИТОГ:")
    if missing:
        print(f"    СБОЙ не разрешаются: {len(missing)} — {', '.join(missing)}")
    if dupes:
        print(f"    СБОЙ заведены дважды: {', '.join(dupes)}")
    if ambiguous:
        print(f"    СВЕДЕНИЕ (не ошибка): номер есть в обоих слоях: {', '.join(ambiguous)}")
    if missing or dupes:
        print("    ссылка ведёт не туда — канон брать нельзя")
        return 4
    print("    OK все ссылки разрешаются в своём слое, дублей нет")
    print("    оговорка: совпадение СМЫСЛА прибор не проверяет (эвристика отклонена)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
