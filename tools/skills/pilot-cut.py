#!/usr/bin/env python3
"""pilot-cut — срез пилота скиллов по живым данным, с названной базой.

Правило, ради которого инструмент и написан (протокол §9): число без базы не
число. Поэтому каждая метрика печатается вместе с источником, окном и охватом.

Источники:
  «виден»    — ~/.local/state/opencode/telemetry/skills-visible.jsonl (context != bench)
  «вызван»   — opencode.db, session_part, type='tool' and name='skill'
  «применён» — opencode.db, session_part, type='text' and текст содержит маркер

База сопоставимости: вызовы и маркеры считаются ТОЛЬКО по сессиям, попавшим в
телеметрию. Иначе числитель и знаменатель про разные множества (так и было
09.12: 21 сессия телеметрии против 1151 в базе).

Флаг --post-fix ограничивает выборку строками после починки каталога сессии
(строки с полем layers): до починки плагин писал только общий слой, и смешивать
их с новыми нельзя.

Выход: читаемый отчёт. Код 0 — всегда (это отчёт, не гейт).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter

TELEMETRY = os.path.expanduser(
    "~/.local/state/opencode/telemetry/skills-visible.jsonl"
)
DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
MARKER = "S7f3c"


def load_telemetry(post_fix_only: bool = False):
    rows = []
    suspicious = 0
    if not os.path.exists(TELEMETRY):
        return rows, suspicious
    with open(TELEMETRY, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("context") == "bench":
                continue
            # Ранние записи (до появления поля context) не имеют метки: строки из
            # /tmp — это бенч, а не живая работа. Считать их живыми = завышать.
            cwd = str(d.get("cwd") or "")
            if not d.get("context") and (cwd.startswith("/tmp") or "bench" in cwd):
                suspicious += 1
                continue
            if post_fix_only and "layers" not in d:
                continue
            rows.append(d)
    return rows, suspicious


def fmt_ts(ts) -> str:
    import datetime

    if not ts:
        return "?"
    return datetime.datetime.fromtimestamp(ts, datetime.UTC).strftime(
        "%Y-%m-%d %H:%M"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Срез пилота скиллов с базой")
    ap.add_argument(
        "--post-fix",
        action="store_true",
        help="только строки после починки каталога сессии (есть поле layers)",
    )
    ap.add_argument("--csv", action="store_true", help="машинный вывод")
    a = ap.parse_args()

    rows, suspicious = load_telemetry(a.post_fix)
    if not rows:
        print("данных нет: телеметрия пуста или не подходит под фильтр")
        return 0
    if suspicious:
        print(f"  отфильтровано как бенч (нет context, cwd в /tmp): {suspicious}")

    ts = [r.get("ts") for r in rows if r.get("ts")]
    sessions = {r.get("session_id") for r in rows if r.get("session_id")}
    per_skill = Counter()
    per_layer = Counter()
    cwds = Counter()
    for r in rows:
        for s in r.get("skills") or []:
            per_skill[s.get("name")] += 1
            per_layer[s.get("layer")] += 1
        cwds[r.get("cwd") or "?"] += 1

    # вызовы и маркеры — на той же базе сессий
    calls = Counter()
    markers = 0
    marker_sessions = set()
    if os.path.exists(DB) and sessions:
        placeholders = ",".join("?" for _ in sessions)
        args = tuple(sessions)
        try:
            con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
            for (name,) in con.execute(
                "select coalesce(json_extract(data,'$.state.input.id'),'(без имени)') "
                "from session_part where type='tool' "
                "and json_extract(data,'$.name')='skill' "
                f"and session_id in ({placeholders})",
                args,
            ):
                calls[name] += 1
            for (sid,) in con.execute(
                "select session_id from session_part where type='text' "
                f"and data like '%{MARKER}%' and session_id in ({placeholders})",
                args,
            ):
                markers += 1
                marker_sessions.add(sid)
            con.close()
        except sqlite3.Error as exc:  # noqa: BLE001
            print(f"предупреждение: база недоступна ({exc})", file=sys.stderr)

    if a.csv:
        print("metric,value,base")
        print(f"visibility_records,{len(rows)},{len(sessions)} sessions")
        print(f"calls,{sum(calls.values())},{len(sessions)} sessions")
        print(f"markers,{markers},{len(marker_sessions)} sessions")
        return 0

    print("СРЕЗ ПИЛОТА СКИЛЛОВ")
    print(
        f"  окно телеметрии: {fmt_ts(min(ts) if ts else None)} … "
        f"{fmt_ts(max(ts) if ts else None)} UTC"
    )
    if ts and min(ts) and max(ts):
        hours = (max(ts) - min(ts)) / 3600
        print(f"  длина окна: {hours:.1f} ч")
    print(f"  охват: {len(rows)} записей / {len(sessions)} сессий")
    if a.post_fix:
        print("  фильтр: только строки после починки каталога сессии (--post-fix)")
    else:
        pre = sum(1 for r in rows if "layers" not in r)
        if pre:
            print(
                f"  ВНИМАНИЕ: {pre} записей без поля layers (до починки каталога "
                "сессии) — их слой и каталог неизвестны"
            )

    print("\n  ВИДЕН (предложен сессии)")
    for name, n in per_skill.most_common():
        print(f"    {name:28} {n}")
    print(f"    всего предложений: {sum(per_skill.values())}")

    print("\n  слои (по предложениям):")
    for layer, n in per_layer.most_common():
        print(f"    {layer:12} {n}")

    print("\n  каталоги сессий:")
    for cwd, n in cwds.most_common(5):
        print(f"    {n:4}  {cwd}")

    print("\n  ВЫЗВАН (инструмент skill) — та же база")
    if calls:
        for name, n in calls.most_common():
            print(f"    {name:28} {n}")
    else:
        print("    вызовов нет")
    print(f"    всего: {sum(calls.values())}")

    print("\n  ПРИМЕНЁН (маркер +" + MARKER + ")")
    print(f"    вхождений: {markers} | сессий: {len(marker_sessions)}")

    if sessions:
        print(
            f"\n  в пересчёте: {sum(per_skill.values()) / len(sessions):.1f} "
            f"предложений на сессию, {sum(calls.values()) / len(sessions):.2f} вызова на сессию"
        )
    print(
        "\n  Оговорка: «предложен» — это записи телеметрии (один запрос = одна "
        "запись), а не отдельные скиллы; конверсию считать только при равных окнах."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
