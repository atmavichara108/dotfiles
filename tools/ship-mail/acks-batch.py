#!/usr/bin/env python3
"""Счёт «снято ack-пачкой» для inbox — числом, без догадок (ЦУ 11.12).

Пачка = несколько записей acks.jsonl с одинаковой меткой времени (снятие
нескольких писем одним движением). Число писем — сумма `moved`, это факт
журнала; «прочитано ли» прибор не знает и не утверждает.
"""
import json
import os
import sys
import time
from collections import Counter

LOG = os.path.expanduser("~/.local/state/ship-mail/acks.jsonl")
WINDOW = 24 * 3600


def _ts(row) -> int:
    """Время записи: epoch-число или ISO-строка («2026-11-07T14:47:09Z»).

    В журнале живут оба формата: ранние записи писались ISO. Прибор без этого
    падал на первом же ISO и молчал — «тихий прибор» вместо счёта.
    """
    raw = row.get("ts")
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        pass
    if isinstance(raw, str):
        try:
            from datetime import datetime

            return int(datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").timestamp())
        except ValueError:
            return 0
    return 0


def main() -> int:
    try:
        rows = [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]
    except OSError:
        return 0
    now = time.time()
    recent = [r for r in rows if now - _ts(r) <= WINDOW]
    if not recent:
        return 0
    by_ts = Counter(_ts(r) for r in recent)
    batch = [r for r in recent if by_ts[_ts(r)] > 1]
    total = sum(int(r.get("moved") or 0) for r in recent)
    in_batch = sum(int(r.get("moved") or 0) for r in batch)
    print(f"СНЯТО: за сутки {total} писем | пачкой {in_batch} "
          f"({len(batch)} ack в общую секунду; прочитано ли — прибор не знает)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
