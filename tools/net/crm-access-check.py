#!/usr/bin/env python3
"""crm-access-check — пара запросов к СРМ с областью: публичный вход и внутренний мост.

Дефект обзора 13.12: имя публичного адреса разрешается в адрес публичного выхода, а
не внутреннего моста — и вопрос «безопасен ли публичный http» нельзя отвечать, глядя на
внутренний путь. Поэтому прибор печатает, КУДА он стучался (разрешённый IP и область),
и считает две полосы разными нормами:

  public-funnel      — публичный путь (funnel). Норма: https 200, http НЕ отдаёт контент.
  internal-bridge    — внутренний мост (100.x). Норма своя: http допустим, мы его только
                       показываем, а не осуждаем.

Если публичный адрес с этой машины не разрешается, публичная полоса помечается
«не измерено изнутри» — это не «чисто».

Выходы: 0 PASS · 4 FAIL (публичный http отдаёт контент) · 3 сеть недоступна.
"""
from __future__ import annotations

import ipaddress
import socket
import sys
import urllib.error
import urllib.request

HOST = "ecommunity108.tail44c8fd.ts.net"
INTERNAL_BASE = "100.121.185.24:18099"


def resolve(host: str) -> list[str]:
    try:
        return [i[4][0] for i in socket.getaddrinfo(host, None)]
    except OSError:
        return []


def is_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or
                a in ipaddress.ip_network("100.64.0.0/10"))


def op():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe(url: str) -> tuple[str, str]:
    try:
        with op().open(url, timeout=12) as r:
            head = f"{r.status} Location={r.headers.get('Location') or '-'}"
            return head, ("content" if len(r.read(200)) > 50 else "empty")
    except urllib.error.HTTPError as e:
        return f"{e.code} Location={e.headers.get('Location') or '-'}", "refused"
    except Exception as e:  # noqa: BLE001
        return type(e).__name__, "unreachable"


def lane(tag: str, base: str) -> tuple[str, bool]:
    """Одна полоса: статус http и то, отдаёт ли контент (для нормативов — только public)."""
    http_head, http_body = probe(f"http://{base}/")
    https_head, https_body = probe(f"https://{base}/")
    print(f"[{tag}] base={base}")
    print(f"[{tag}]  https / → {https_head} | body={https_body}")
    print(f"[{tag}]  http  / → {http_head} | body={http_body}")
    return http_body, (tag == "public-funnel")


def main() -> int:
    addrs = resolve(HOST)
    public = [a for a in addrs if is_public(a)]
    internal = [a for a in addrs if not is_public(a)]
    print(f"resolve {HOST}: public={sorted(set(public)) or '—'} internal={sorted(set(internal)) or '—'}")

    rc = 3
    if public:
        lane("public-funnel", HOST)
        _, pub_http_body = probe(f"http://{HOST}/")
        if pub_http_body == "unreachable":
            print("ИТОГ: FAIL — публичный путь недоступен (не измерено, не «чисто»)")
        elif pub_http_body == "content":
            print("ИТОГ: FAIL — публичный http отдаёт содержимое без редиректа (дефект)")
            rc = 4
        else:
            print("ИТОГ: PASS — публичный http контент не отдаёт")
            rc = 0
    else:
        print("ИТОГ: публичный путь не измерен изнутри (имя резолвится только во внутреннее)")

    # внутренний мост — отдельная полоса, своя норма (http допустим)
    body, _ = lane("internal-bridge", INTERNAL_BASE)
    if body == "unreachable":
        print("[internal-bridge] недоступен — не ошибка публичной нормы")
    else:
        print("[internal-bridge] норма отличная: http допустим, вход рабочий")
    return rc


if __name__ == "__main__":
    sys.exit(main())