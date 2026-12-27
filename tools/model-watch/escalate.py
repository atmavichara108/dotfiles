#!/usr/bin/env python3
"""Эскалация алерта сторожа шлюза: из «окна, которое никто не читает» — в
адресуемое ожидание с дедупликацией.

Зачем: watch.py корректно фиксирует DEGRADED/ERROR, но адресата у этого факта
не было — сторож кричал в пустоту (305 алертов за неделю, реакция ноль).
Ротатор как машина DEGRADED только констатирует, реакции в rotate.py нет.

Как работает:
  * читает JSON watch.py (stdout/--file) и нормализует причину в ключ;
  * статус ACTIVE → сбрасывает стейт, молчит;
  * причина НОВАЯ или та же, но молчит дольше --ttl-minutes →
    `waits.py add` адресату (по умолчанию ЦУ) с условием возврата;
  * повтор той же причины в пределах TTL → молчок (анти-спам).

Сетевых отправок не делает: письма шлёт человек, когда ждущее ожидание
требует решения. Ожидание — машиночитаемый сигнал, его видно в `waits list`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

DOTFILES = os.path.expanduser("~/dotfiles")
WAITS = os.path.join(DOTFILES, "tools", "ship-mail", "waits.py")
STATE_DIR = os.path.expanduser("~/.local/state/opencode/watch-escalate")
STATE_FILE = os.path.join(STATE_DIR, "last.json")
DEFAULT_OWE = "ses_eceb23a71ffeJO9QnFou8VngZC"  # ЦУ / Hubmaster (координатор)
DEFAULT_BY = "ses_eda56e1d3ffeyC6AIk1mwgxw1L"   # Механик / Мастерская багфикс


def _norm_warnings(d: dict) -> list[str]:
    """Причина деградации как стабильный ключ: без цифр латентности и времени."""
    out = []
    for w in d.get("warnings", []) or []:
        s = str(w)
        # plausible_*:free-code / slow_alias:free-general:12345ms — убираем числа
        parts = s.split(":")
        if parts and parts[0] == "slow_alias":
            parts = parts[:2]
        out.append(":".join(parts))
    for a in d.get("aliases", []) or []:
        if not a.get("ok"):
            out.append("down:" + str(a.get("alias")))
    return sorted(set(out))


def classify(warnings: list[str]) -> str:
    """Тег причины: DEGRADED перестаёт значить «шлюз лежит».

    Заказ ЦУ 2026-12-13: различать классы, чтобы деградация не читалась как
    недоступность. Порядок важен: сначала фальсификация (модель ответила, но
    соврала), потом латентность, потом доступность.
    """
    w = " ".join(warnings)
    if "plausible_content_mismatch" in w or "plausible_path_fabrication" in w \
            or "plausible_empty" in w or "plausible_fail" in w:
        classes = []
        for part in warnings:
            if part.startswith(("plausible_content_mismatch",
                                "plausible_path_fabrication",
                                "plausible_empty", "plausible_fail")):
                bits = part.split(":")
                classes.append(bits[0].replace("plausible_", ""))
        uniq = sorted(set(classes)) or ["unknown"]
        return "falsification:" + "+".join(uniq)
    if "slow_alias" in w:
        return "latency"
    if "smoke_fail" in w or "down:" in w:
        return "availability"
    if "evidence_" in w:
        return "evidence"
    return "unknown"


def cause_key(d: dict) -> str:
    # Группа по КЛАССУ, не по конкретному фальшивому файлу. Иначе
    # plausible_path_fabrication:free-code:main.py и ...:utils.py считаются
    # двумя разными поломками и алерт повторяется с каждым прогоном сторожа.
    # За 2026-12-13 это давало три алерта за 30 мин при одной и той же причине.
    def _class_warnings(warnings: list[str]) -> list[str]:
        return [classify(warnings)]

    body = json.dumps(
        {"status": d.get("status"), "reason_tag": _class_warnings(d.get("warnings") or [])},
        ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(key: str, ts: int, status: str) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"key": key, "ts": ts, "status": status,
                   "iso": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, f,
                  ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def human_cause(d: dict) -> str:
    st = d.get("status")
    warns = "; ".join(_norm_warnings(d)) or "причина не названа"
    bad = [str(a.get("alias")) for a in d.get("aliases", []) or [] if not a.get("ok")]
    tail = (" | упавшие: " + ", ".join(bad)) if bad else ""
    return f"{st}: {warns}{tail}"


def main() -> int:
    ap = argparse.ArgumentParser(description="эскалация алерта сторожа шлюза")
    ap.add_argument("--file", default="", help="файл с JSON watch.py (иначе stdin)")
    ap.add_argument("--owe", default=DEFAULT_OWE,
                    help="кому адресовать ожидание (sessionID)")
    ap.add_argument("--by", default=DEFAULT_BY, help="кто эскалирует")
    ap.add_argument("--ttl-minutes", type=int, default=360,
                    help="молчок по повтору той же причины (по умолчанию 6 ч)")
    ap.add_argument("--dry-run", action="store_true", help="только показать решение")
    a = ap.parse_args()

    raw = ""
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            raw = f.read()
    else:
        raw = sys.stdin.read()

    try:
        d = json.loads(raw or "{}")
    except Exception:
        print("escalate: несчитываемый ввод — ожидание не открываю", file=sys.stderr)
        return 0

    status = str(d.get("status") or "").upper()
    now = int(time.time())
    # 25.12, слово ЦУ (cu-waits-degraded4-answer-1225, четвёртый цикл): дедуп
    # по СТАТУСУ, не по классу причины — пока провайдер деградирован, новые
    # watch-ожидания с тем же ref не открываются. Причина остаётся в `what`.
    # 27.12, замечание ЦУ (cu-waits-degraded5-answer-1227): статус ФЛАПАЕТ
    # (DEGRADED → ERROR → DEGRADED), и по ключу на статус открывались два
    # ожидания от одного корня. Для любого не-ACTIVE статуса — ОДИН класс
    # ключа "degraded" (ref watch-degraded); конкретный статус и причина —
    # в `what`/журнале. ACTIVE (""/OK) — сброс стейта, следующая деградация —
    # новое ожидание.
    key = "degraded" if status not in ("ACTIVE", "", "OK") else ""
    st = load_state()

    # ACTIVE — алерт снимается, стейт сбрасывается (следующая деградация — новая)
    if status in ("ACTIVE", "", "OK"):
        if a.dry_run:
            print("dry-run: ACTIVE → ожидание не нужно, стейт не тронут")
            return 0
        save_state(key, now, status or "ACTIVE")
        return 0

    if st.get("key") == key:
        age_min = (now - int(st.get("ts", 0))) / 60 if st.get("ts") else 10 ** 9
        if a.dry_run:
            print(f"dry-run: статус {status} не менялся {age_min:.0f} мин — "
                  "молчок (анти-цикл ЦУ 24.12: без нового watch-ожидания)")
        return 0

    cause = human_cause(d)
    tag = classify(d.get("warnings") or [])
    ref = f"watch-{key}"
    what = (f"degraded_reason: {tag} — провайдеры шлюза деградированы: " + cause +
            " — разобрать причину и/или вернуть ACTIVE")
    cond = ("статус провайдеров ACTIVE в provider-health.jsonl (проверка "
            "watch.py) или причина устранена и зафиксирована")

    cmd = [sys.executable, WAITS, "add", "--owe", a.owe, "--what", what,
           "--type", "mandate", "--ttl-minutes", str(a.ttl_minutes),
           "--return-condition", cond, "--ref", ref]
    if a.dry_run:
        print("dry-run: открыл бы ожидание →")
        print("  owe:", a.owe)
        print("  what:", what)
        print("  ref:", ref)
        return 0

    if a.dry_run:
        print("dry-run: стейт не пишется")
        return 0
    os.makedirs(STATE_DIR, exist_ok=True)
    save_state(key, now, status)
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        print("escalate: waits add rc=%d %s" % (r.returncode, (r.stderr or out)[:200]),
              file=sys.stderr)
        return 1
    print("ESCALATED %s → %s: %s" % (ref, a.owe, cause))
    return 0


if __name__ == "__main__":
    sys.exit(main())