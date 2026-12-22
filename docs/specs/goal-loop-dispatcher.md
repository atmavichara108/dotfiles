---
type: Spec
kind: task
project: dotfiles
spec-home: docs/specs/
title: Внешний долговечный диспетчер goal-loop (durable goal dispatcher)
status: proposed
timestamp: 2026-12-19
owner: Mechanic (мастерская багфикса) → ИЦ (рантайм)
basis: слово владельца 2026-12-19 (basis: quoted): «выполняй. а так же разреши расходжение наилучшим образом, пускай каноничесская спецификация будет 120 сек. и не забывай отчитываться перед цу и иц»
---

# Внешний долговечный диспетчер goal-loop

## 0. Зачем

`/loop` сегодня держится на самом агенте: на предпоследнем шаге модель обязана
вспомнить о само-письме, а лимит шагов OpenCode V2 снимает инструменты на
последнем шаге. Если ход оборвался (лимит шагов, падение провайдера, сжатие
контекста), незакрытая цель остаётся в `~/.local/state/opencode/goals/<sid>.json`,
а продолжить её некому. Это класс дефекта «молчаливая потеря цели».

Гарантия, которую даёт этот механизм (не «задача всегда завершится» — провайдер,
OpenCode, инструменты и человек могут остановить работу):

> **Каждая запущенная цель приходит в явное терминальное состояние
> DONE / BLOCKED / STOPPED либо в видимое RETRY-PENDING с записью попытки.**

## 1. Канонический интервал (слово владельца 2026-12-19)

**120 секунд** — единый канон шага сторожа пробуждения:
`wake-sweep.timer` и `goal-dispatch.timer` идут с `OnUnitActiveSec=120s`.

Расхождение, которое снимается этим каноном: `systemd/.config/systemd/user/wake-sweep.timer`
имел `OnUnitActiveSec=120s`, а `Description` и `docs/specs/agent-circuit-homeostasis.md`
говорили «300с». Источник правды — фактический код таймера (120с) и слово владельца;
описания приводятся к 120с, фактические 300с нигде не остаются.

## 2. Архитектура

- **Процесс:** `tools/goal/dispatch.py` (stdlib-only, Python 3).
- **Запуск:** `goal-dispatch.service` (Type=oneshot) по `goal-dispatch.timer`
  каждые 120с; `TimeoutStartSec=60` (предел зависшего прохода для oneshot;
  `RuntimeMaxSec` на Type=oneshot systemd не действует — man systemd.service),
  `OnFailure=goal-dispatch-fail.service`.
- **Состояние диспетчера:** `~/.local/state/opencode/goal-dispatch/`
  - `state.json` — по сессии: `state`, `attempts`, `failures`, `last_prompt_ts`,
    `next_attempt_ts`, `goal_updated_at`, `reason`, `changed_ts`;
  - `journal.jsonl` — меты-только журнал решений (без тел писем и секретов);
  - `lock` — `flock`, single-flight всего прохода.
- **Чтение цели:** сайдкары `~/.local/state/opencode/goals/ses_*.json`
  (источник правды — `goal.py`, Р-042). Диспетчер только читает цель и
  **никогда** не дописывает её (пункты закрывает сама сессия с evidence).
- **Зов:** `POST /api/session/<sid>/prompt` (та же ручка и тот же предпроверочный
  контур, что и у `tools/ship-mail/wake.py`: сессия жива, не busy).

Письмо-себе (`/loop` на предпоследнем шаге) остаётся резервным сигналом и
аудит-следом; решение о продолжении принимает диспетчер по факту на диске.

## 3. Решение по цели (порядок правил)

Для каждого сайдкара `goals/ses_<sid>.json`:

| # | Условие | Состояние | Зов |
|---|---------|-----------|-----|
| 1 | `status == paused` | `PAUSED` | нет |
| 2 | `status == done` | `DONE` (терминальное) | нет |
| 3 | `status == dropped` | `STOPPED` (терминальное, причина «goal dropped») | нет |
| 4 | все пункты `done` (и список не пуст) | `DONE` (терминальное) | нет |
| 5 | есть пункт `blocked` | `BLOCKED` (терминальное, причина — текст пункта) | нет |
| 6 | цель не обновлялась > `--stale-days` (7) | `ORPHAN-STALE` (терминальное) | нет |
| 7 | сессия не жива (HTTP 404) | `ORPHAN` (терминальное) | нет |
| 8 | API недоступен/ошибка | `RETRY-PENDING` (failures++, backoff) | нет |
| 9 | сессия busy (`time.updated > time.idle`) | `BUSY` (не будим) | нет |
| 10 | `attempts >= --max-attempts` (24; попытки без прогресса) | `STOPPED` («бюджет попыток исчерпан») | нет |
| 11 | `now < next_attempt_ts` (окно backoff) | `RETRY-PENDING` (ждём) | нет |
| 12 | иначе | `RETRY-PENDING` («resumed») | да |

Правила 4–7 терминальны: запись остаётся, повторного зова нет. Состояние
пересчитывается каждый проход; если цель изменилась (снят blocked, сессия
ожила), решение меняется само.

**Прогресс:** если `goal.updated_at` новее `last_prompt_ts` — работа шла,
`attempts` сбрасывается в 0, `failures` тоже.

**Backoff:** повторный зов одной сессии — не чаще
`min(120 * 2^(n-1), 3600)` секунд после предыдущей успешной попытки.
Первый зов — сразу. Неудачный зов (API error) увеличивает `failures` и
сдвигает `next_attempt_ts` по той же формуле, окно не «сгорает».

**Лимит на проход:** `--max-wakes 3` — за один проход будится не более трёх
сессий, чтобы сбой не превратился в шторм зовов.

## 4. Текст зова

Детерминированный, короткий, без состояния цели в тексте:

```text
[goal-dispatch] Цель не закрыта, ход остановлен. Продолжай канон /loop:
python3 ~/dotfiles/tools/goal/goal.py next (пункт в работу до начала,
закрытие только с evidence), финал — goal.py marker.
Не начинай новую цель. Продолжать нельзя — goal.py item block с причиной.
```

## 5. Single-flight и дедупликация

1. Весь проход под `flock(LOCK_EX|LOCK_NB)` на `goal-dispatch/lock`:
   второй экземпляр (ручной запуск, наложение таймера) выходит с `already running`.
2. На сессию — окно backoff (`next_attempt_ts`) и проверка busy: пока идёт
   ход, зов не отправляется.
3. После успешного зова сессия становится busy (`time.updated > time.idle`),
   что само по себе гасит повтор до конца хода.

## 6. Сторож самого диспетчера

1. Каждый проход пишет `heartbeat_ts` в `state.json`.
2. `dispatch.py watchdog` проверяет свежесть heartbeat: старше
   `3 * 120 = 360с` → `rc=1` и журнальная запись `watchdog` — «диспетчер
   молчит», чтобы отказ диспетчера не был тихим.
3. `OnFailure=goal-dispatch-fail.service` → `dispatch.py incident --reason ...`
   пишет запись в `~/.local/state/opencode/incidents/` (класс
   `goal-dispatch-fail`), видимую утреннему разбору инцидентов.
4. `TimeoutStartSec=60` обрывает зависший oneshot-проход: процесс убивается,
   ОС закрывает fd и `flock` замок освобождается сам. (`RuntimeMaxSec` здесь
   неприменим: man systemd.service прямо говорит, что на Type=oneshot он не
   действует; спека исправлена по факту и вердикту verifier 19.12.)

## 7. CLI

```text
dispatch.py once [--dry-run] [--max-wakes N] [--max-attempts N] [--stale-days D]
dispatch.py status          # таблица состояний по сессиям (терминальные — явно)
dispatch.py watchdog        # rc=0 свежо, rc=1 молчит
dispatch.py incident --reason "..."
```

`--dry-run` печатает решения и **не** шлёт prompt (сухой прогон для проверки
на живом состоянии без побочных зовов).

## 8. Критерии приёмки

1. Спека эта — единый источник; `wake-sweep.timer` Description и
   `docs/specs/agent-circuit-homeostasis.md` говорят 120с, код таймера 120с.
2. `tools/goal/dispatch.py` реализует правила §3–§6; `--dry-run` не шлёт зовов.
3. Тесты (`tools/goal/test_dispatch.py`, stdlib unittest, фейковый API):
   DONE, BLOCKED, STOPPED (бюджет, drop), ORPHAN (404), ORPHAN-STALE,
   resume→backoff (дедуп), busy, API error (без падения), single-flight,
   прогресс сбрасывает счётчик, watchdog.
4. Сухой прогон на живом состоянии: решения читаемы, зовов нет.
5. Независимый verifier (модель ≠ автор) PASS; `ship-check` PASS.
6. `wake-sweep` и `goal-dispatch` — оба 120с; юниты в `systemd/.config/systemd/user/`.

## 9. Вне scope

- Безусловная гарантия «задача завершилась результатом» — не обещается.
- Автоправка цели (закрытие пунктов, старт пунктов) — не делает диспетчер.
- Включение таймера на живой машине — шаг ИЦ/владельца (канон гомеостаза §6).
