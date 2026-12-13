#!/usr/bin/env python3
"""crm-access-check — публичный вход и внутренний мост СРМ, без слепого следования.

Почему без редиректа (13.12): стандартный клиент сам идёт по 302 на защищённую
ступень — и открытый протокол читается как «200 с содержимым». Этим обожглись дважды:
ЦУ и мой прибор. Теперь redirect не исполняется: печатается статус, Location и длина
тела — содержимое (десятки КБ) и пустой редирект перестают выглядеть одинаково.

Модель риска (строка ЦУ 13.12): защита открытого входа опирается на поведение
ВНЕШНЕГО компонента — публикации Tailscale (funnel). Если оно изменится без нашего ведома,
содержимое по открытому протоколу может пойти напрямую. Поэтому порог «содержимое» и
ежедневный прогон — единственное раннее предупреждение: PASS здесь значит «сейчас
редиректит», а не «защищено навсегда».
Полосы:
  public-funnel   — публичный путь. Норма: https 200 с телом; http НЕ отдаёт контент
                   (302/301/403/404 — норма).
  internal-bridge — внутренний мост (100.x:18099). Норма своя: http допустим.

Выходы: 0 PASS · 4 публичный http отдаёт контент · 3 сеть недоступна.
"""
from __future__ import annotations

import ipaddress
import socket
import sys
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Не идти по редиректу: иначе «открытый протокол» читается как 200."""

    def redirect_request(self, *a, **k):
        return None


HOST = "ecommunity108.tail44c8fd.ts.net"
INTERNAL_BASE = "100.121.185.24:18099"
TAILNET_PREFIX = ipaddress.ip_network("100.64.0.0/10")


def is_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or a in TAILNET_PREFIX)


def resolve(host: str) -> list[str]:
    try:
        return [i[4][0] for i in socket.getaddrinfo(host, None)]
    except OSError:
        return []


def op():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def probe(url: str) -> tuple[str, str]:
    """Запрос без редиректа. → (сводка, verdict: content|redirect|empty|unreachable)."""
    try:
        with op().open(url, timeout=12) as r:
            body = r.read()
            head = f"{r.status} Location={r.headers.get('Location') or '-'} len={len(body)}"
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:  # noqa: BLE001
            pass
        head = f"{e.code} Location={e.headers.get('Location') or '-'} len={len(body)}"
    except Exception as e:  # noqa: BLE001
        return type(e).__name__, "unreachable"
    if len(body) > 200:
        return head, "content"
    kind = "redirect" if head.startswith(("302", "301")) else "empty"
    return head, kind


def lane(tag: str, base: str) -> tuple[str, str]:
    http_head, http_kind = probe(f"http://{base}/")
    https_head, https_kind = probe(f"https://{base}/")
    print(f"[{tag}] base={base}")
    print(f"[{tag}]  https / → {https_head} | {https_kind}")
    print(f"[{tag}]  http  / → {http_head} | {http_kind}")
    return http_kind, https_kind


def main() -> int:
    addrs = resolve(HOST)
    public = sorted({a for a in addrs if is_public(a)})
    internal = sorted({a for a in addrs if not is_public(a)})
    print(f"resolve {HOST}: public={public or '—'} internal={internal or '—'}")

    rc = 3
    if public:
        http_kind, _ = lane("public-funnel", HOST)
        if http_kind == "unreachable":
            print("ИТОГ: FAIL — публичный путь недоступен (не измерено изнутри, не «чисто»)")
        elif http_kind == "content":
            print("ИТОГ: FAIL — публичный http отдаёт содержимое без редиректа (дефект)")
            rc = 4
        else:
            print("ИТОГ: PASS — публичный http контент не отдаёт (редирект/отказ)")
            rc = 0
    else:
        print("ИТОГ: публичный путь не измерен изнутри (имя резолвится только во внутреннее)")

    lane("internal-bridge", INTERNAL_BASE)
    print("[internal-bridge] норма своя: http допустим (вход внутри tailnet)")
    return rc


if __name__ == "__main__":
    sys.exit(main())