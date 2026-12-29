#!/usr/bin/env python3
"""vk_send_gate.py — детерминированный гейт первого касания VK (кафедра).

Вердикт по каталогу артефактов черновика и команде отправки:
  ALLOW      — команда отправки, все проверки пройдены, мандат есть;
  ALLOW-DRAFT— подготовка черновика (команда без флага отправки);
  DENY       — хотя бы одна проверка не пройдена (причина в выводе).

Проверки:
  1. карточка лида (card.md или card.json) существует и не пуста;
  2. facts.md: >= 3 строк с источником (URL или маркер «источник»/«source»);
  3. draft.txt существует и не пуст;
  4. checklist.json: валиден и passed == true;
  5. первые непустые 2 строки draft.txt не совпадают с первыми строками
     отправленного лога (--sent-log, CSV: ищется столбец first_line/текст);
  6. если команда содержит флаг отправки (--send, messages.send): mandate.json
     с непустыми mandate и by.

Метаданные-only: содержимое черновика в вывод не печатается, секреты не читаются.
Код возврата: 0 = ALLOW/ALLOW-DRAFT, 1 = DENY.
Самотесты: selftest.py рядом с этим файлом.
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

SEND_RE = re.compile(r"(--send\b|messages\.send)", re.IGNORECASE)
SOURCE_RE = re.compile(r"(https?://|источник|source)", re.IGNORECASE)


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return ""


def _first_lines(text: str, n: int = 2):
    return [ln.strip() for ln in text.splitlines() if ln.strip()][:n]


def check(artifacts: Path, command: str, sent_log: Path | None) -> tuple[bool, str, list[str]]:
    """Возвращает (allow, verdict, reasons)."""
    reasons: list[str] = []

    card = artifacts / "card.md"
    if not card.exists():
        card = artifacts / "card.json"
    if not _read(card).strip():
        reasons.append("нет карточки лида (card.md/card.json)")

    facts = _read(artifacts / "facts.md")
    fact_lines = [ln for ln in facts.splitlines() if ln.strip() and SOURCE_RE.search(ln)]
    if len(fact_lines) < 3:
        reasons.append(f"мало фактов с источниками: {len(fact_lines)} < 3")

    draft = _read(artifacts / "draft.txt")
    if not draft.strip():
        reasons.append("черновик пуст или отсутствует (draft.txt)")

    chk_path = artifacts / "checklist.json"
    chk_ok = False
    if not chk_path.exists():
        reasons.append("нет результата чек-листа (checklist.json)")
    else:
        try:
            chk = json.loads(_read(chk_path))
            chk_ok = chk.get("passed") is True
            if not chk_ok:
                fails = chk.get("fails") or ["без списка"]
                reasons.append(f"чек-лист не пройден: {fails}")
        except (json.JSONDecodeError, AttributeError):
            reasons.append("checklist.json не читается")

    if sent_log is not None and sent_log.exists() and draft.strip():
        draft_head = _first_lines(draft, 2)
        try:
            with sent_log.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    # Лог хранит первые 2 строки отправленного в first_line и
                    # first_line_2; если второй колонки нет — сверяем по первой.
                    row_head = [ln for ln in (row.get("first_line") or "").splitlines() if ln.strip()]
                    row_head_2 = (row.get("first_line_2") or "").strip()
                    if row_head_2:
                        row_head.append(row_head_2)
                    if row_head and row_head[: len(draft_head)] == draft_head[: len(row_head)]:
                        reasons.append("повтор первых строк с отправленным логом")
                        break
        except (OSError, csv.Error):
            reasons.append("sent-log не читается")

    is_send = bool(SEND_RE.search(command))
    if is_send:
        mandate_path = artifacts / "mandate.json"
        mandate_ok = False
        if not mandate_path.exists():
            reasons.append("команда отправки без mandate.json (нет мандата)")
        else:
            try:
                m = json.loads(_read(mandate_path))
                mandate_ok = bool(m.get("mandate")) and bool(m.get("by"))
                if not mandate_ok:
                    reasons.append("mandate.json без mandate/by")
            except (json.JSONDecodeError, AttributeError):
                reasons.append("mandate.json не читается")

    if reasons:
        return False, "DENY", reasons
    return True, ("ALLOW" if is_send else "ALLOW-DRAFT"), []


def main() -> int:
    ap = argparse.ArgumentParser(description="Гейт первого касания VK (metadata-only)")
    ap.add_argument("--artifacts", required=True, help="каталог артефактов черновика")
    ap.add_argument("--command", default="", help="команда отправки (для проверки мандата)")
    ap.add_argument("--sent-log", default=None, help="CSV отправленного лога")
    a = ap.parse_args()

    allow, verdict, reasons = check(
        Path(a.artifacts), a.command, Path(a.sent_log) if a.sent_log else None
    )
    print(f"{verdict}: {a.artifacts}")
    for r in reasons:
        print(f"  reason: {r}")
    return 0 if allow else 1


if __name__ == "__main__":
    sys.exit(main())
