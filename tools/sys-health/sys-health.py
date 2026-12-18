#!/usr/bin/env python3
"""sys-health — тихий сторож служб и прокси (fail-open, без прав и секретов).

Инцидент 2026-11-05: TG-сторожа и proxy падали, но об этом узнавали постфактум.
Скрипт проверяет ключевые user-службы; если служба мертва — поднимает её и пишет
факт в журнал. Прокси правит отдельный proxy-healthcheck (mode auto); здесь только
сверка, не молчание.

Журнал: ~/dotfiles/logs/sys-health/sys-health.jsonl (меты-only).
Коды: 0 ок · 2 есть поднятые/неподнятые службы · 1 ошибка запуска.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
LOG_DIR = os.path.join(HOME, "dotfiles/logs/sys-health")
LOG = os.path.join(LOG_DIR, "sys-health.jsonl")
PROXY_MODE = os.path.join(HOME, ".config/proxyctl/mode")
PROXY_CONF = os.path.join(HOME, ".config/environment.d/proxy.conf")

SERVICES = [
    "portal-tg-guard.service",
    "serp-tg-guard.service",
    "dv-tg-guard.service",
    "tg-guard.service",
    "trademind-tg-guard.service",
    "captain-panel-bot.service",
]
PROXY_PORTS = [10808, 10809]  # HAPP только; Tor живёт отдельным chromium-tor


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _append(entry: dict) -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _is_active(unit: str) -> bool:
    r = subprocess.run(["systemctl", "--user", "is-active", unit],
                       capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "active"


def _port_open(port: int) -> bool:
    r = subprocess.run(["ss", "-ltn"], capture_output=True, text=True)
    return f":{port} " in r.stdout


def check_proxy() -> dict:
    mode = ""
    if os.path.exists(PROXY_MODE):
        mode = open(PROXY_MODE, encoding="utf-8").read().strip()
    conf = ""
    if os.path.exists(PROXY_CONF):
        conf = open(PROXY_CONF, encoding="utf-8").read()
    ports = {p: _port_open(p) for p in PROXY_PORTS}
    # HAPP — приоритет: оба порта обязательны, Tor не считается заменой.
    ok = ports.get(10808, False) and ports.get(10809, False) and mode in ("happ", "auto")
    return {"mode": mode or "unknown", "ports": ports, "ok": ok,
            "ALL_PROXY_in_conf": "ALL_PROXY" in conf}


BROKER_UNIT = "tg-broker.service"
FD_WARN = int(os.environ.get("SYS_HEALTH_BROKER_FD_WARN", "800") or 800)
INCIDENTS_DIR = os.path.join(HOME, ".local/state/opencode/incidents")


def _fd_decision(fds: int, soft_limit: int) -> str:
    """Класс состояния fd: ok / warn (>FD_WARN) / emfile (у порога — EMFILE).

    Инцидент 18.12: soft-лимит 1024 был исчерпан утечкой watch-сокетов,
    брокер перестал принимать клиентов (EMFILE/Errno 24) — заметили по сбою
    отправки, а не прибором. Порог эскалации — 90% soft-лимита.
    """
    if soft_limit > 0 and fds >= int(soft_limit * 0.9):
        return "emfile"
    if fds > FD_WARN:
        return "warn"
    return "ok"


def _pid_of(unit: str) -> int:
    r = subprocess.run(["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"],
                       capture_output=True, text=True, timeout=10)
    try:
        return int((r.stdout or "0").strip() or 0)
    except ValueError:
        return 0


def _fd_count(pid: int) -> tuple[int, int]:
    """(открытых fd, soft-лимит) процесса; на ошибке чтения — (0, 0)."""
    try:
        n = len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return 0, 0
    soft = 0
    try:
        with open(f"/proc/{pid}/limits", encoding="utf-8") as f:
            for line in f:
                if line.startswith("Max open files"):
                    cols = line.split()
                    soft = int(cols[3]) if len(cols) > 3 and cols[3].isdigit() else 0
                    break
    except OSError:
        pass
    return n, soft


def _incident_fd(payload: dict) -> None:
    """Metadata-only запись инцидента (без текстов/секретов)."""
    try:
        os.makedirs(INCIDENTS_DIR, exist_ok=True)
        with open(os.path.join(INCIDENTS_DIR, "broker-fd.jsonl"), "a",
                  encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


def check_broker_fd() -> dict:
    """fd процесса брокера TG: warn >800; у порога (EMFILE) — авто-рестарт."""
    pid = _pid_of(BROKER_UNIT)
    if pid <= 0:
        return {"ok": False, "reason": "брокер не запущен", "pid": 0, "fds": 0}
    fds, soft = _fd_count(pid)
    state = _fd_decision(fds, soft)
    out = {"ok": state == "ok", "pid": pid, "fds": fds, "soft": soft, "state": state}
    if state in ("warn", "emfile"):
        _append({"ts": _now(), "class": "broker-fd", **out})
    if state == "emfile":
        subprocess.run(["systemctl", "--user", "restart", BROKER_UNIT],
                       capture_output=True, text=True)
        _incident_fd({"ts": _now(), "kind": "broker-fd", "state": state,
                      "pid": pid, "fds": fds, "soft": soft, "action": "restart"})
        out["action"] = "restart"
    return out


def _selftest_fd() -> int:
    cases = [(19, 65536, "ok"), (801, 65536, "warn"), (950, 1024, "emfile")]
    ok = True
    for fds, soft, want in cases:
        got = _fd_decision(fds, soft)
        print(f"{'PASS' if got == want else 'FAIL'} fd_decision({fds},{soft}) → {got} (want {want})")
        ok = ok and got == want
    print("SELFTEST:", "PASS 3/3" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    if "--selftest" in sys.argv:
        return _selftest_fd()
    started, failed = [], []
    for unit in SERVICES:
        if _is_active(unit):
            continue
        subprocess.run(["systemctl", "--user", "start", unit],
                       capture_output=True, text=True)
        time.sleep(1)
        if _is_active(unit):
            started.append(unit)
        else:
            failed.append(unit)

    proxy = check_proxy()
    broker_fd = check_broker_fd()
    entry = {"ts": _now(), "class": "sys-health", "services": SERVICES,
             "started": started, "failed": failed, "proxy": proxy,
             "broker_fd": broker_fd,
             "rc": 2 if (started or failed or broker_fd.get("state") in ("warn", "emfile")) else 0}
    if started or failed or not proxy["ok"] or broker_fd.get("state") in ("warn", "emfile"):
        _append(entry)

    if failed:
        print("SYS-HEALTH FAIL: не поднялись службы: " + ", ".join(failed))
        return 2
    if started:
        print("SYS-HEALTH STARTED: " + ", ".join(started))
        return 2
    if broker_fd.get("state") == "emfile":
        print(f"SYS-HEALTH EMFILE: tg-broker fd={broker_fd['fds']}/{broker_fd.get('soft')} "
              f"— рестарт выполнен, инцидент записан")
        return 2
    if broker_fd.get("state") == "warn":
        print(f"SYS-HEALTH WARN: tg-broker fd={broker_fd['fds']} (порог {FD_WARN})")
        return 2
    print(f"SYS-HEALTH OK services={len(SERVICES)} proxy.mode={proxy['mode']} "
          f"ports={proxy['ports']} broker_fd={broker_fd.get('fds')}/{broker_fd.get('soft')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
