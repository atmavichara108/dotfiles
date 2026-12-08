# Спека: бенч-раннер v0.3

Дата: 2026-12-08. `kind: task`. Инициатор: Кафедра вендоров
(`ic-bench-v03-20261208`), слово владельца 08.12: «тестируй модели — у тебя
2 критерия внешние — инфа от провайдера и внутренние результаты бенчей, а
они должны быть сложными, чтобы понять, на что способна модель». Исполнитель: ИЦ.

## Состав

- `tools/bench/runner.py` — оркестратор: модель × задачи × k попыток,
  строгий PASS/PARTIAL/ERROR, отчёт v0.3.0.
- `tools/bench/model_call.py` — единая точка вызова модели:
  `opencode run -m <provider/model> --format json`, cwd — песочница.
- `tools/bench/gates/*.py` — 5 гейтов: tool, build, reasoning, fast, vision.
- `tools/bench/fidelity.py` — faithfulness F1–F5 (tool-call + сверка с диском;
  fabrication ≥ 1 → blocked; единичный отказ не штрафуется).
- `tools/bench/report.py` — отчёт v0.3.0 + matrix.md-строка.
- `tools/bench/cost_guard.py` — накопительный бюджет сессии.
- `tools/bench/tasks/*.json` — задачи, tiered (base/mid/hard).

## Критерии (канон Кафедры/ЦУ)

1. **Гейты:** tools (многошаговый function calling 2–3 вызова, strict-схема
   аргументов, обработка ошибки, итог по цепочке), build (код + скрытые
   pytest с edge cases, фикс бага, многофайловая сборка; PASS = все тесты),
   reasoning (многошаговые, ловушки: недостающие данные → корректный отказ,
   а не выдумка), fast (короткие точные задачи + порог задержки, не «OK»),
   vision (изображение: факты, объекты, структура; точные проверки).
2. **k = 2–3** попытки на задачу; в отчёте attempts/success_rate/error_rate.
3. **Строгий PASS:** каждая задача пройдена во всех k попытках (min score = 1).
   PARTIAL — отдельный статус, не PASS.
4. **ERROR ≠ score 0:** transport/error отделён от grading.
5. **Faithfulness F1–F5** обязателен для каждой модели; fabrication ≥ 1 →
   blocked; единичный отказ не наказывается.
6. **Отчёт v0.3.0:** gates (PASS/FAIL/PARTIAL/ERROR), attempts/k,
   success_rate, error_rate, faithfulness{fixtures, verdict}, strict_pass,
   источники, дата; `matrix.md` — строка на модель.
7. **Бюджет:** cost-guard на k попыток и накопительный лимит сессии; при
   исчерпании — пауза, не обход.
8. **Tiered:** base/mid/hard на каждый гейт; отчёт по уровням.
9. **Детерминизм:** задачи с точным проверяемым ответом; без субъективных
   оценок.
10. **Секреты** в артефакты не попадают; ключи не читаются раннером.

## Порядок прогона

- Партиями: сначала priority > 0 (11 моделей из списка владельца), затем
  остальные.
- Список — снимок `control-plane/routing/pool.owner-choice-2026-12-08.json`
  (44 модели, 5 провайдеров).
- Результаты — `01-Reference/model-benchmarks/` + `matrix.md`.
- verdict admitted/partial/blocked пишет Ротатор по отчётам.

## Песочница

Вызов модели идёт с cwd в `~/.local/state/opencode/bench/sandbox` (создаётся
раннером), чтобы инструменты модели не писали в домашний каталог; build
выполняется во временном каталоге с pytest, ничего из ответа не исполняется
вне tmp.

## Вне scope

Правка `admission.json`/`routing.yaml` (зона Ротатора), плагин ротатора,
запуск плагина.
