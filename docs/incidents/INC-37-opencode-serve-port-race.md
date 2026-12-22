# INC-37: opencode-serve.service тихо умер — гонка порта 49374 с TUI-serve

- **Дата:** 2026-12-21
- **Статус:** исправлено (ExecStartPre ждёт освобождения порта)
- **Область:** systemd user units / OpenCode v2 serve

## Symptom

После рестарта TUI-сессии (21.12 17:52) `systemctl --user status opencode-serve.service`
→ `inactive (dead)`, Main PID exited 0 через 188 мс. Эндпоинт при этом работал —
порт 49374 слушал процесс `opencode serve --service` (PID 404029), порождённый
TUI-сессией (ppid = TUI). Надзора systemd нет: если сессия закроется, порт умрёт,
юнит не поднимется.

## Repro

```bash
systemctl --user status opencode-serve.service --no-pager
# Main PID: 404389 (code=exited, status=0/SUCCESS), Duration: 188ms
ss -ltnp | grep 49374   # слушает НЕ юнитовский процесс
journalctl --user -u opencode-serve -n 6
# 17:52:17 Main process exited, status=143 (kill serve при opencode-reload)
# 17:52:22 Scheduled restart, Started  → exit 0 за 188 мс
```

## Root cause

`opencode-reload` (супер+o) убивает юнитовский serve (SIGTERM → status 143 →
`Restart=on-failure` через 5 с). Новая TUI-сессия мгновенно стартует свой
`opencode serve --service`, который успевает занять порт 49374 на 6 секунд раньше
юнита. `opencode serve` 2.6.6 при занятом порте завершается с кодом 0 (не ошибка) —
юнит выходит «успешно» и остаётся мёртвым.

## Fix

`systemd/.config/systemd/user/opencode-serve.service`:
- `ExecStartPre=/bin/sh -c 'until ! ss -ltn | grep -q ":49374 "; do sleep 5; done'`
  — ждать освобождения порта (цикл с шагом 5 с);
- `TimeoutStartSec=0` — лимит старта снят: юнит ожидает в состоянии
  `activating (start-pre)` и подхватывает порт, когда TUI-serve умирает
  вместе со своей сессией.

## Evidence

- `systemd-analyze --user verify` → rc=0
- loop-тест: порт занят → цикл держится; порт свободен → exit 0
- юнит-тест `ss`/`grep` на 49374 (занят) и 49999 (свободен)
- после deploy: юнит в `activating (start-pre)`, лог ExecStartPre
