# INC-34: OpenCode не копирует в буфер обмена (tmux гасит DCS-обёртку OSC 52)

- **Дата:** 2026-12-19
- **Статус:** исправлено
- **Область:** tmux / OpenCode TUI (OpenTUI)

## Symptom

Копирование из OpenCode TUI (Unicode/сообщения) показывает «Copied to clipboard», но системный буфер не меняется; в остальных приложениях копирование работает.

## Repro

1. OpenCode v2.6.4 запущен внутри tmux 3.8a (`TERM=tmux-256color`, клиент Alacritty с `osc52 = "CopyPaste"`).
2. `set -g set-clipboard on` в tmux, `allow-passthrough` по умолчанию `off`.
3. Копируем из OpenCode — буфер остаётся прежним.
4. Синтетическая проверка: запись в pty активной панели `ESC ]52;c;<b64> BEL` → буфер меняется (YES); та же запись в DCS-обёртке `ESC P tmux; ESC ESC ]52;c;<b64> BEL ESC \` при `allow-passthrough off` → буфер не меняется (NO).

## Root cause

OpenTUI/OpenCode при наличии `$TMUX` оборачивает OSC 52 в tmux DCS passthrough (`ESC Ptmux;...`). tmux 3.3+ молча отбрасывает passthrough-последовательности, пока `allow-passthrough` выключен; расширение по умолчанию — `off`. Ошибка молчаливая: OpenCode считает запись в терминал успешной.

Дополнительный фактор: в окружении tmux-сервера был устаревший `XAUTHORITY=/tmp/xauth_tFRHwq` (файл не существовал), из-за чего нативный X11-путь (xclip/нативный clipboard) из панелей падал; актуальный путь — `/tmp/xauth_cciAiA` (Alacritty). Live-глобальный env tmux обновлён на актуальный.

## Fix

В `tmux/.tmux.conf` добавлено:

```
set -g allow-passthrough on
```

Live применено `tmux set-option -g allow-passthrough on` (работает без перезапуска сервера).
Ветка: `task/tmux-allow-passthrough-20261219`, коммит `69449c3` (push в origin).
Дополнительно: `tmux set-environment -g XAUTHORITY /tmp/xauth_cciAiA`.

## Evidence

- `tmux show-options -g allow-passthrough` → `allow-passthrough on`
- Изолированная проверка конфига `tmux -L __cliptest -f tmux/.tmux.conf show-options -g allow-passthrough` → `on`
- Синтетика на активной панели: raw OSC52 → YES; DCS off → NO; DCS on → YES.
- `tmux load-buffer -w` обновляет системный буфер (цепочка tmux → Alacritty → X11 исправна).
- Владелец подтвердил: «буфер заработал».
