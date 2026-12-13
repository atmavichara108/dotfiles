#!/usr/bin/env python3
"""crm-access-check — пара запросов к публичному СРМ: защищённый и открытый.

Зачем 13.12: чек-лист защиты нашёл дефект — публичный http отдаёт CRM с кодом 200 и
без редиректа. Проверять надо парой (https/http), с выводом заголовков, а не «проверил
глазами». Секреты не участвуют: запросы к `/` и `/healthz` без авторизации.

Выходы: 0 — защищённый отвечает, открытый НЕ отдаёт контент (редирект/отказ);
        4 — открытый вход отдаёт содержимое (дефект);
        3 — сеть/хост недоступен (молчание прибора).
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.request

HOST = "ecommunity108.tail44c8fd.ts.net"


def probe(scheme: str, path: str = "/") -> tuple[str, str]:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # без прокси: мерим не его
    try:
        with op.open(f"{scheme}://{HOST}{path}", timeout=12) as r:
            head = f"{r.status} Location={r.headers.get('Location') or '-'} Server={r.headers.get('Server', '?')}"
            return head, "content" if len(r.read(200)) > 50 else "empty"
    except urllib.error.HTTPError as e:
        head = f"{e.code} Location={e.headers.get('Location') or '-'}"
        return head, "refused"
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}", "unreachable"


def main() -> int:
    rows = []
    unreachable = 0
    for scheme in ("https", "http"):
        for path in ("/", "/healthz"):
            head, body = probe(scheme, path)
            rows.append(f"{scheme} {path} → {head} | body={body}")
            if body == "unreachable":
                unreachable += 1
            print(rows[-1])
    # Критерий: http / не должен отдавать контент (редирект/отказ/пусто)
    http_root = probe("http", "/")[1]
    if unreachable >= 3:
        print("ИТОГ: FAIL — хост недоступен (молчание прибора)")
        return 3
    if http_root in ("content",):
        print("ИТОГ: FAIL — открытый вход отдаёт содержимое (http → 200 без редиректа)")
        return 4
    print("ИТОГ: PASS — открытый вход контент не отдаёт")
    return 0


if __name__ == "__main__":
    sys.exit(main())