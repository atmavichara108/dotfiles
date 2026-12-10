#!/usr/bin/env python3
"""l9-summary — сводка по журналу L9 (мандат ЦУ 10.12, вариант «Г»).

Что считает (и только это, по слову ЦУ):
  * внешние уникальные вопросы и частота повторов;
  * темы — группировка по совпадению значимых слов (детерминированно, не на глаз);
  * «где поиск ответил мимо» — по полю scores;
  * сколько раз сработал порог — по служебным строкам event=cap.

Устройство по правилам §9 (канон кафедры):
  * «внешний» = source=внешний; тесты живут в ОТДЕЛЬНОМ файле, а не фильтруются
    по слову «тест» (правило ЦУ 10.12: фильтрация по слову — гадание);
  * если поля нет — прибор говорит «нет», а не подставляет ноль: метрика без
    данных не печатается как число;
  * паспорт: путь, строки, mtime, sha256 файла журнала — иначе сводка не
    привязана к снимку.

Коды возврата: 0 — сводка напечатана; 3 — журнала нет.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import sys

DEFAULT_LOG = os.path.expanduser(
    "~/Projects/ability-lab/.cache/lab-l9/query-log.jsonl"
)
STOP = {
    "как", "где", "что", "чтобы", "и", "в", "во", "на", "по", "с", "со", "не",
    "ли", "это", "для", "из", "о", "об", "же", "у", "к", "ко", "от", "до", "за",
    "при", "или", "а", "но", "так", "если", "чем", "устроен", "описано",
    "оформить", "есть", "быть", "нужно", "можно",
}


def tokens(text: str) -> set:
    words = re.findall(r"[а-яёa-z0-9\-]+", text.lower())
    return {w for w in words if len(w) > 2 and w not in STOP}


def load(path: str):
    rows, bad = [], 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                bad += 1
    return rows, bad


def journal_passport(path: str, rows, bad: int) -> list:
    st = os.stat(path)
    with open(path, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()[:12]
    when = datetime.datetime.fromtimestamp(st.st_mtime, datetime.UTC)
    return [
        f"журнал: {path}",
        f"снимок: строк={len(rows)} битых={bad} размер={st.st_size} б "
        f"sha256={sha} mtime={when.strftime('%Y-%m-%d %H:%M:%S')} UTC",
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description="Сводка журнала L9 (внешние вопросы)")
    ap.add_argument("--log", default=None,
                    help="путь журнала; по умолчанию — как пишет лаборатория "
                         "(LAB9_QUERY_LOG_PATH, иначе основной журнал линии)")
    ap.add_argument("--top", type=int, default=10, help="сколько тем/вопросов печатать")
    a = ap.parse_args()

    # Путь — ровно как у пишущего: LAB9_QUERY_LOG_PATH, иначе основной журнал.
    # Иначе сводка читает одно, а журнал пишется в другое (класс «две базы»,
    # предупреждение ЦУ 10.12).
    how = "по умолчанию (как пишет лаборатория)"
    log_path = a.log
    if not log_path:
        env_path = os.environ.get("LAB9_QUERY_LOG_PATH", "").strip()
        if env_path:
            log_path = os.path.expanduser(env_path)
            how = "из LAB9_QUERY_LOG_PATH (как пишет лаборатория)"
        else:
            log_path = DEFAULT_LOG

    if not os.path.isfile(log_path):
        print(f"журнала нет: {log_path}  [{how}]", file=sys.stderr)
        return 3

    rows, bad = load(log_path)
    print("СВОДКА ЖУРНАЛА L9")
    for line in journal_passport(log_path, rows, bad):
        print(f"  {line}")
    print(f"  источник пути: {how}")

    # Служебные строки: event=cap (срабатывание порога) — не вопросы.
    events = [r for r in rows if r.get("event")]
    caps = [r for r in events if r.get("event") == "cap"]
    questions = [r for r in rows if not r.get("event")]

    src = collections.Counter(r.get("source") or "(нет поля)" for r in questions)
    print(f"  source: {dict(src)}")
    # Правило ЦУ 10.12: тесты — в отдельном журнале, не в основном. Проверяем
    # не «слово тест в тексте» (гадание), а файл: в основном не должно быть
    # прогонов с source=lab. Исторические записи до правила называем историей.
    is_main = os.path.abspath(log_path) == os.path.abspath(DEFAULT_LOG)
    lab_n = src.get("lab", 0)
    if lab_n:
        if is_main:
            print(f"  ВНИМАНИЕ: в основном журнале {lab_n} записей source=lab —")
            print("  по правилу ЦУ 10.12 тесты/прогоны идут в отдельный файл;")
            print("  записи до правила — история, в сводку внешних не входят.")
        else:
            print(f"  файл не основной: записей lab={lab_n} — это журнал прогонов,")
            print("  его внешние строки считать как реальные вопросы нельзя.")

    ext = [r for r in questions if r.get("source") == "внешний"]
    by_text = collections.Counter(r.get("query", "") for r in ext)

    print(f"\n  ВНЕШНИЕ ВОПРОСЫ: записей {len(ext)} | уникальных текстов {len(by_text)}")
    if not by_text:
        print("    внешних записей нет — сводка по темам не строится (это не ноль, это нет данных)")
    for text, n in by_text.most_common(a.top):
        print(f"    x{n:<3} {text[:100]}")

    # Темы: жадная группировка по общим значимым словам (детерминированно).
    items = list(by_text.items())
    used, clusters = set(), []
    for i, (text, _n) in enumerate(items):
        if i in used:
            continue
        group, shared = [i], tokens(text)
        for j, (other, _m) in enumerate(items):
            if j == i or j in used:
                continue
            if shared & tokens(other):
                group.append(j)
                shared |= tokens(other)
        used.update(group)
        clusters.append(group)
    clusters.sort(key=lambda g: (-len(g), -sum(items[i][1] for i in g)))
    print(f"\n  ТЕМЫ (по общим словам, порог — любое общее значимое слово): {len(clusters)}")
    for g in clusters[: a.top]:
        common = set.intersection(*[tokens(items[i][0]) for i in g]) if len(g) > 1 else set()
        weight = sum(items[i][1] for i in g)
        head = ", ".join(sorted(common)) if common else "одиночный вопрос"
        print(f"    группа (текстов {len(g)}, записей {weight}): общие слова — {head}")
        for i in g[:6]:
            text, n = items[i]
            print(f"      x{n:<3} {text[:88]}")

    # «Где мимо»: только по scores. Нет поля — метрика не печатается числом.
    with_scores = [r for r in ext if isinstance(r.get("scores"), list) and r["scores"]]
    print("\n  ГДЕ ОТВЕТИЛ МИМО (по scores)")
    if not with_scores:
        print(f"    НЕТ ДАННЫХ: поле scores отсутствует в {len(ext)} внешних строках —")
        print("    метрика не считается (нужна правка лаборатории: scores в строку журнала).")
    else:
        weakest = sorted(with_scores, key=lambda r: max(r["scores"]))[: a.top]
        print(f"    внешних строк со scores: {len(with_scores)} из {len(ext)}")
        for r in weakest:
            top_score = max(r["scores"]) if r["scores"] else None
            print(f"    top-1 score={top_score} | {r.get('query', '')[:80]}")
            for path in (r.get("top") or [])[:3]:
                print(f"        {path}")

    print("\n  ПОРОГ 20 (event=cap)")
    if not caps:
        print("    НЕТ ДАННЫХ: служебных строк event=cap нет — срабатывания порога")
        print("    не записываются (нужна правка лаборатории).")
    else:
        print(f"    срабатываний: {len(caps)}")
        per = collections.Counter(c.get("query", "") for c in caps)
        for text, n in per.most_common(a.top):
            print(f"    x{n:<3} {text[:90]}")
        cut_real = [c for c in caps if c.get("query", "") in by_text]
        print(f"    затронули реальные внешние вопросы: {len(cut_real)}")

    print("\n  Оговорка: «уникальный текст» — единица по слову ЦУ; повторы одного")
    print("  текста считаются частотой, а не отдельными вопросами.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
