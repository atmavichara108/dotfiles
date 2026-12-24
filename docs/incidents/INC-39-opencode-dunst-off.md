# INC-39: dunst-оповещения из OpenCode — убраны словом владельца

- **Дата:** 2026-12-24
- **Статус:** исправлено
- **Область:** opencode-global плагин bugfix-capture
- **Основание:** слово владельца 21.12 «убери все оповещения в даст из опенкода»
  + «эти тоже» (скрин dunst-попапов, 21.12).

## Symptom

OpenCode всплывал в dunst попапами: «OpenCode Capture: Сбой захвачен …»,
«OpenCode Recovery: boot-sweep …», «OpenCode Recovery: Субагент … упал …».
Владелец потребовал убрать канал целиком.

## Repro

```bash
rg -n 'notify-send' ~/dotfiles/opencode-global/.config/opencode/lib/bugfix-capture-helpers.js
# Phase 3 notifyUser → exec("notify-send …") — единственный канал popup'ов
rg -n 'notifyUser' ~/dotfiles/opencode-global/.config/opencode/plugins/bugfix-capture.ts
# 3 вызова: capture / boot-sweep / subagent-recovery
```

## Root cause

Плагин bugfix-capture (BF-20261010-01, Phase 3) дублировал каждый захват сбоя
системным попапом через notify-send. Канал — один (notifyUser), вызовов — три.

## Fix

- `lib/bugfix-capture-helpers.js`: удалены `notifyUser` и импорты
  `node:child_process`/`promisify` (использовались только им).
- `plugins/bugfix-capture.ts`: удалены импорт `notifyUser` и все 3 вызова.
- Наблюдаемость сохранена: журнал `~/.local/state/opencode/incidents/`
  (capture/), очередь `pending/` (routeIncident), synthetic-сообщения
  родителю упавшего субагента (notifyParent) — это письма в сессию, не dunst.

## Evidence

- `bun build --target=bun --external @opencode/plugin` → rc=0 (синтаксис валиден)
- `rg notifyUser|notify-send` по обоим файлам → только комментарии-пояснения
- Эталон-проба до правки: те же условия сборки (control)
- Ветка `task/opencode-no-dunst-20261224`
