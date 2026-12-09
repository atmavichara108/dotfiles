#!/usr/bin/env python3
"""Сводка видимости скиллов (вариант А, Spellmaster): из телеметрии плагина
`skills-telemetry` — сколько раз скилл БЫЛ ПРЕДЛОЖЕН сессиям, по дням.

Это не «вызван» и не «применён»: три разные метрики, их не смешивать.

Использование:
  python3 tools/skills/visible-stats.py            # таблица по скиллам
  python3 tools/skills/visible-stats.py --csv      # машинный формат
"""
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

LOG = os.path.expanduser(
    "~/.local/state/opencode/telemetry/skills-visible.jsonl")


def load(path=LOG):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        pass
    return rows


def coverage(rows, include_bench=False):
    """Окно и охват: число без базы не число (§9 в приложении к метрике)."""
    rows = [r for r in rows
            if include_bench or r.get("context") != "bench"]
    if not rows:
        return {"окно": None, "записей": 0, "сессий": 0, "слои": {}}
    ts = [int(r.get("ts", 0)) for r in rows]
    lo = datetime.fromtimestamp(min(ts), tz=timezone.utc)
    hi = datetime.fromtimestamp(max(ts), tz=timezone.utc)
    per_layer = Counter()
    for r in rows:
        ls = r.get("layers") or sorted({x.get("layer") for x in (r.get("skills") or [])})
        for layer in ls:
            if layer:
                per_layer[layer] += 1
    return {
        "окно": f"{lo:%Y-%m-%d %H:%M} … {hi:%Y-%m-%d %H:%M} UTC",
        "длительность_ч": round((max(ts) - min(ts)) / 3600, 1),
        "записей": len(rows),
        "сессий": len({r.get("session_id") for r in rows}),
        "слои": dict(per_layer),
    }


def summarize(rows, include_bench=False):
    per_skill = Counter()
    per_day = defaultdict(Counter)
    sessions = set()
    for row in rows:
        if not include_bench and row.get("context") == "bench":
            continue
        day = datetime.fromtimestamp(int(row.get("ts", 0)),
                                     tz=timezone.utc).strftime("%Y-%m-%d")
        sessions.add(row.get("session_id"))
        for s in row.get("skills") or []:
            name = s.get("name") or "?"
            per_skill[name] += 1
            per_day[day][name] += 1
    return per_skill, per_day, len(sessions)


def main(argv):
    rows = load()
    include_bench = "--include-bench" in argv
    per_skill, per_day, sessions = summarize(rows, include_bench=include_bench)
    if "--csv" in argv:
        w = csv.writer(sys.stdout)
        w.writerow(["day", "skill", "offered"])
        for day in sorted(per_day):
            for name, n in sorted(per_day[day].items()):
                w.writerow([day, name, n])
        return 0
    bench = sum(1 for r in rows if r.get("context") == "bench")
    cov = coverage(rows, include_bench=include_bench)
    print(f"записей: {len(rows)} (бенч: {bench}; "
          f"{'включены' if include_bench else 'исключены'} — см. --include-bench), "
          f"сессий: {sessions}")
    print(f"окно: {cov['окно']} ({cov.get('длительность_ч')} ч) | охват: "
          f"{cov['записей']} записей / {cov['сессий']} сессий")
    print(f"слои: {cov['слои']}")
    if not per_skill:
        print("данных нет: плагин пишет только после первого запроса")
        return 0
    print(f"\n{'скилл':<24} {'предложен раз':>13}")
    for name, n in per_skill.most_common():
        print(f"{name:<24} {n:>13}")
    print("\nпо дням:")
    for day in sorted(per_day)[-7:]:
        total = sum(per_day[day].values())
        print(f"  {day}: {total} предложений, {len(per_day[day])} скиллов")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
