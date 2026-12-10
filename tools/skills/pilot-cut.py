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
их с новыми нельзя. В этом режиме хвост отчёта печатает ПРЕЖНИЕ ЗАПИСИ
отдельной строкой: они — история другого качества данных (слой и каталог
не записывались), и не должны попадать ни в одно число среза.

Выход: читаемый отчёт.
Коды возврата: 0 — отчёт пригоден; 4 — ПАСПОРТ НЕПРИГОДЕН (числа не печатаются,
их нельзя переписывать). Гейт без последствия — не гейт (протокол §9 п.7).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter

TELEMETRY = os.environ.get("PILOT_CUT_TELEMETRY") or os.path.expanduser(
    "~/.local/state/opencode/telemetry/skills-visible.jsonl"
)
DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
MARKER = "S7f3c"
SELF = os.path.abspath(__file__)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(SELF)))
CATALOG = os.path.join(REPO, "docs", "skills", "catalog.json")
MIN_SKILLS_HINT = 7  # общий слой: минимум, который обязан быть в каждой записи


def sha12_file(path: str) -> str:
    import hashlib

    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:12]
    except OSError:
        return "?"


def tool_state() -> list:
    """Версия прибора: хеш файла, своя ветка и main — тремя разными фактами.

    «Вне коммита» и «не влито в main» — разные вещи, и путать их нельзя
    (замечание ЦУ 10.12): первое отправляет искать несохранённую правку, второе —
    ждать выкладки. Поэтому печатаем оба сравнения отдельно.
    """
    import subprocess

    def blob_sha(ref: str):
        import hashlib

        r = subprocess.run(["git", "-C", REPO, "show", f"{ref}:{rel}"],
                           capture_output=True)
        if r.returncode != 0:
            return None
        return hashlib.sha256(r.stdout).hexdigest()[:12]

    h = sha12_file(SELF)
    rel = os.path.relpath(SELF, REPO)
    br = subprocess.run(["git", "-C", REPO, "rev-parse", "--abbrev-ref", "HEAD"],
                        capture_output=True, text=True).stdout.strip() or "?"
    head = blob_sha("HEAD")
    main = blob_sha("origin/main")

    if head is None:
        first = f"pilot-cut.py sha256={h} — в HEAD ({br}) файла нет: правка не закоммичена"
    elif head == h:
        first = f"pilot-cut.py sha256={h} — совпадает с HEAD ветки {br}"
    else:
        first = (f"pilot-cut.py sha256={h} (диск) ≠ HEAD {br} sha256={head}"
                 " — незакоммиченная правка")

    if main is None:
        second = f"в origin/main файла нет: паспорт воспроизводим только из ветки {br}"
    elif main == h:
        second = "совпадает и с origin/main: паспорт воспроизводим"
    else:
        second = (f"в origin/main другое (sha256={main}): не влито, "
                  f"паспорт воспроизводим только из ветки {br}")
    return [first, second]


def denominator() -> str:
    """Знаменатель «из 25» — с названным файлом и хешем (ЦУ 10.12)."""
    if not os.path.isfile(CATALOG):
        return "знаменатель: docs/skills/catalog.json НЕ НАЙДЕН — «N из M» без базы"
    try:
        with open(CATALOG, encoding="utf-8") as fh:
            n = len(json.load(fh).get("skills") or [])
    except (OSError, ValueError):
        return "знаменатель: docs/skills/catalog.json НЕ ЧИТАЕТСЯ — «N из M» без базы"
    return f"знаменатель: docs/skills/catalog.json sha256={sha12_file(CATALOG)} скиллов={n}"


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


def history_block(all_rows, post_fix_rows) -> str:
    """Прежние записи — отдельным срезом, а не «частью числа» (цель сессии, i3).

    До починки каталога сессии плагин не писал ни слоя, ни настоящего каталога
    (cwd был каталогом процесса сервера). Эти строки не хуже и не лучше — они
    ДРУГОГО качества: с пост-фиксом их смешивать нельзя, а сравнивать слои
    вообще не о чем. Поэтому они печатаются в хвосте отчёта, с явной причиной.
    """
    hist = [r for r in all_rows if "layers" not in r]
    if not hist:
        return ""
    ts = [r.get("ts") for r in hist if r.get("ts")]
    sids = {r.get("session_id") for r in hist if r.get("session_id")}
    out = [
        "\n  ПРЕЖНИЕ ЗАПИСИ — история, отдельным срезом (не в числах выше)",
        f"    {len(hist)} записей / {len(sids)} сессий | окно "
        f"{fmt_ts(min(ts) if ts else None)} … {fmt_ts(max(ts) if ts else None)} UTC",
        "    поле layers отсутствует: слой и каталог сессии не записывались",
        "    (каталогом был процесс сервера, а не сессия) — сравнение слоёв и",
        "    каталогов с пост-фиксом бессмысленно; смешивать нельзя.",
    ]
    post = sum(1 for r in post_fix_rows if r.get("session_id") in sids)
    if post:
        out.append(
            f"    {post} записей в выбранных сессиях относятся к новому качеству —"
            " они посчитаны сверху."
        )
    return "\n".join(out)


def journal_state() -> str:
    """Снимок журнала: сколько строк и когда читали. Позволяет сверить «тот же прогон»."""
    import datetime

    try:
        st = os.stat(TELEMETRY)
        lines = sum(1 for _ in open(TELEMETRY, "rb"))
        when = datetime.datetime.fromtimestamp(st.st_mtime, datetime.UTC)
        return (f"журнал: строк={lines} размер={st.st_size} б "
                f"mtime={when.strftime('%Y-%m-%d %H:%M:%S')} UTC")
    except OSError:
        return "журнал: недоступен"


def main() -> int:
    ap = argparse.ArgumentParser(description="Срез пилота скиллов с базой")
    ap.add_argument(
        "--post-fix",
        action="store_true",
        help="только строки после починки каталога сессии (есть поле layers)",
    )
    ap.add_argument("--csv", action="store_true", help="машинный вывод")
    a = ap.parse_args()

    # ОДИН снимок на весь паспорт (ЦУ 10.12): раньше грузилось дважды, и при
    # дописывании журнала числа могли прийти из разных снимков. Теперь строки
    # читаются один раз, фильтр --post-fix применяется в памяти.
    all_rows, suspicious = load_telemetry(False)
    rows = [r for r in all_rows if "layers" in r] if a.post_fix else all_rows
    if not rows:
        print("данных нет: телеметрия пуста или не подходит под фильтр")
        print(history_block(all_rows, rows))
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

    # Арифметика паспорта сама себя проверяет (ЦУ 10.12) — В ЛЮБОМ режиме,
    # включая --csv: иначе гейт обходится одним флагом.
    total_skills = sum(per_skill.values())
    total_layers = sum(per_layer.values())
    # 1) Структурная связь: считается одним циклом, поэтому сегодня истинна
    #    ВСЕГДА. Держим её как замок на будущее — если кто-то расщепит счёт на
    #    два прохода, она загорится. Не выдаём её за доказательство качества.
    struct_ok = total_layers == total_skills
    # 2) Непустая проверка: запись с полем layers обязана содержать общий слой,
    #    то есть минимум MIN_SKILLS_HINT скиллов. Может сработать по-настоящему:
    #    именно так выглядел бы дефект «слой потерян при фильтрации».
    short = [(r.get("ts"), r.get("cwd"), len(r.get("skills") or []))
             for r in rows if "layers" in r
             and len(r.get("skills") or []) < MIN_SKILLS_HINT]

    def verdict() -> None:
        print(f"  {'OK  ' if struct_ok else 'СБОЙ'} сумма по слоям = сумма предложений: "
              f"{total_layers} = {total_skills} (замок от расщепления счёта)")
        if short:
            names = ", ".join(f"{fmt_ts(t)} {c} ({n})" for t, c, n in short[:3])
            print(f"  СБОЙ записей с общим слоем < {MIN_SKILLS_HINT} скиллов: "
                  f"{len(short)} — {names}")
        else:
            print(f"  OK   записей с общим слоем < {MIN_SKILLS_HINT} скиллов: 0")

    if not struct_ok or short:
        verdict()
        print("  ПАСПОРТ НЕПРИГОДЕН: числа не полные или из разных снимков.")
        print("  числа НЕ печатаются; код возврата 4 — паспорт брать нельзя.")
        return 4  # протокол §9 п.7: приговор обязан менять код возврата

    if a.csv:
        print("metric,value,base")
        print(f"visibility_records,{len(rows)},{len(sessions)} sessions")
        print(f"calls,{sum(calls.values())},{len(sessions)} sessions")
        print(f"markers,{markers},{len(marker_sessions)} sessions")
        return 0

    print("СРЕЗ ПИЛОТА СКИЛЛОВ")
    print("  паспорт:")
    for line in tool_state():
        print(f"    {line}")
    print(f"    {denominator()}")
    print(f"    {journal_state()}")
    print(f"    снимок: один проход по журналу, {len(all_rows)} пригодных записей")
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
    verdict()

    print("\n  ВИДЕН (предложен сессии)")
    for name, n in per_skill.most_common():
        print(f"    {name:28} {n}")
    print(f"    всего предложений: {sum(per_skill.values())}")
    print(f"    уникальных имён: {len(per_skill)}")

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
    hist = history_block(all_rows, rows) if a.post_fix else ""
    if hist:
        print(hist)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
