#!/usr/bin/env python3
"""funnel-check — публикации Tailscale Funnel только из разрешённого списка.

Зачем (P0 12–13.12): приложение СРМ оказалось доступно из публичного интернета —
`tailscale funnel` указывал на 18099. Портал публиковался через funnel на 18090 (что
тоже расходилось с мандатом), потом корень перевели на СРМ. Ни один из этих шагов не
был виден ни одному прибору: `ship-check` смотрел файлы, а не сеть.

Правило: funnel — только на порты из tools/net/funnel-allow.json, каждая запись с
основанием (канон/слово владельца). Всё остальное — FAIL (rc=4), а не предупреждение.

Выходы: 0 — публикаций нет или все разрешены; 4 — есть запрещённая публикация;
3 — не удалось прочитать состояние tailscale (это тоже FAIL: молчание прибора).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ALLOW = os.path.join(HERE, "funnel-allow.json")


def read_allow() -> dict[int, dict]:
    try:
        with open(ALLOW, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        print(f"funnel-check: не прочитал allowlist {ALLOW}: {exc}", file=sys.stderr)
        return {}
    return {int(item["port"]): item for item in data.get("allowed", []) if "port" in item}


def funnel_status() -> str | None:
    try:
        r = subprocess.run(["tailscale", "funnel", "status"],
                           capture_output=True, text=True, timeout=15)
        return r.stdout or r.stderr
    except Exception as exc:  # noqa: BLE001
        print(f"funnel-check: tailscale недоступен: {exc}", file=sys.stderr)
        return None


def published_ports(status: str) -> list[int]:
    """Порты, реально опубликованные funnel (строки «proxy http://127.0.0.1:PORT»)."""
    ports: list[int] = []
    in_funnel = False
    for line in status.splitlines():
        if line.strip().startswith("# Funnel on") or "Funnel on)" in line:
            in_funnel = True
        if not in_funnel:
            continue
        if "proxy http://127.0.0.1:" in line:
            tail = line.split("proxy http://127.0.0.1:", 1)[1].strip()
            port = "".join(ch for ch in tail if ch.isdigit())
            if port:
                ports.append(int(port))
    # если «Funnel on» не встретилось — публикаций нет
    return sorted(set(ports))


def main() -> int:
    status = funnel_status()
    if status is None:
        return 3
    ports = published_ports(status)
    allow = read_allow()
    bad = [p for p in ports if p not in allow]
    if not ports:
        print("funnel-check: публикаций нет — FAIL нет")
        return 0
    for p in ports:
        if p in allow:
            print(f"funnel-check: {p} разрешён ({allow[p].get('ref', '—')})")
        else:
            print(f"funnel-check: {p} ОПУБЛИКОВАН БЕЗ ОСНОВАНИЯ — нарушение")
    if bad:
        print(f"ИТОГ: FAIL — запрещённые публикации: {bad}")
        return 4
    print("ИТОГ: PASS — публикуется только разрешённое")
    return 0


if __name__ == "__main__":
    sys.exit(main())
