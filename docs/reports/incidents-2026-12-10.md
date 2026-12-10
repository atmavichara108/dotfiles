---
type: Report
title: "Разбор инцидентов за 24ч по correlation_id — 2026-12-10"
date: 2026-12-10
window: "2026-12-09 13:00 — 2026-12-10 13:00 MSK"
method: "bugfix-capture: pending/*.json (сырые) + *.djsonl (дедупл.), группировка по correlation_id"
status: complete
---

# Разбор инцидентов 24ч — 2026-12-10

Окно: последние 24 часа. Источники: `~/.local/state/opencode/incidents/`
(сырые `pending/*.json` + дедуплицированные `<проект>.djsonl`).

## Главная поправка к диагностке 08.12

«173 инцидента» — это **не 173 события**, а шум счётчика. По `correlation_id`
за сутки — **10 уникальных инцидентов**, из которых **два (квоты 429) дают
~95% событий**. Лечить надо не «инциденты», а два конкретных канала.

## Топ correlation_id (дедупл., счётчик накопительный за всю историю кореляции)

| Корреляция | Класс | Подсказка | События | Сессий | Проект |
|---|---|---|---|---|---|
| `3f98a3f4…` | provider-quota | 429 | 859 | 2 | dotfiles |
| `a77f7656…` | provider-quota | 429 | 698 | 3 | OpenCode-Vault |
| `33da320d…` | provider-timeout | timeout | 263 | 3 | dotfiles |
| `cb605b1f…` | unknown | provider-error-generic | 126 | 4 | OpenCode-Vault |
| `49cddb74…` | tool-fail | tool-exec-error | 55 | 2 | OpenCode-Vault |
| `edbca158…` | tool-fail | tool-exec-error | 48 | 2 | dotfiles |

Свежие сырые записи за 24ч — **43**, за последние 2 часа — **2** (1 timeout +
1 quota): **квоты всё ещё active, не история**.

## Классы (сумма по кореляциям)

```
provider-quota   1557   ← 78%
provider-timeout  263   ← 13%
unknown           129
tool-fail         113
```

Проекты: dotfiles 1175, OpenCode-Vault 887.
Маршруты: `workflow-retry-then-stop` 1820, `sysop-report` 129,
`zone-executor` 113.

## Сессии-источники (сырые, за 24ч)

```
16  ses_spe11s2026no7Chair01     (chair, dotfiles)   — timeout+quota+tool
 9  ses_ea02cc0d8ffeFXUsAX9UeQWs2D (Vault)           — quota+tool+unknown
 7  ses_ece7b76c8ffeOkYZqZe38QbTVx (dotfiles)        — quota+timeout+tool
 5  ses_eceb23a71ffeJO9QnFou8VngZC (ЦУ, Vault)       — quota+tool+unknown
 3  ses_da50218e0ffePXxNf8KiadL6mS (dotfiles)        — timeout
```

## Root cause и что с этим делать

1. **Квоты (429) — главный источник.** Привязать к конкретному провайдеру
   **невозможно**: `bugfix-capture.ts` пишет в запись только `error_class`,
   `safe_hint`, `correlation_id`, `session_id` — **поля `provider`/`model` нет**.
   Это дефект телеметрии захвата (инцидент-находка ниже). В пуле 5 провайдеров
   (`opencode`, `opencode-go`, `nvidia`, `amd-radeon`, `zai`) — какой исчерпан,
   из записей не следует. **Действие:** добавить provider/model в capture-запись
   (это infra-правка, маршрут `meta`/ИЦ, не зона Mechanic). До этого — читать
   расход квоты по провайдерам из логов шлюза, не из capture.

2. **provider-timeout (263)** — те же сессии, что и квоты; вероятно следствие
   перегрузки/отсутствия живого провайдера в цепочке ротатора. `rotator/latest.json`
   пуст (`providers: []`) — старый зонд очищен, новых данных нет. Связка
   «timeout + пустой ротатор» — повод проверить, живой ли провайдер в пуле.

3. **tool-fail (113, `tool-exec-error`)** — маршрут `zone-executor (bash-dev/util-dev/stow-ops)`.
   Это не провайдеры, а спотыкания инструментов в 2 сессиях. Отдельный хвост,
   не срочный: маршрутизация уже верная.

4. **unknown / provider-error-generic (129)** — маршрут `sysop-report`; 4 сессии
   Vault. Generic-класс без деталей — Again телеметрия не различает.

## Находка-дефект (в маршрут meta/ИЦ, не чиню сам — вне зоны Mechanic)

**`bugfix-capture.ts` не пишет provider/model в инцидент.** Событие `retry`
несёт `error{type,message,status}` и провайдера, но в запись уходят только
класс/подсказка/корреляция. Следствие: по 429-квотам нельзя определить, какой
провайдер исчерпан, — а это ровно тот вопрос, ради которого capture и ставился.
Правка: в `capture("provider", …)` добавить `provider: ev.provider ?? ev.model?.providerID`,
`model: ev.model?.id`. Маршрут — `meta` (инфраструктура OpenCode).

## Вывод одной строкой

Сутка = два квотных кореля + таймауты + спотыкания инструментов; 95% шума —
квоты, а какой провайдер исчерпан — не видно из-за пропуска provider в capture.
Первое действие: правка capture (meta); второе: проверить живого провайдера в пуле.