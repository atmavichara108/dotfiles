---
type: Incident
id: INC-29
title: "Алерты сторожа шлюза: причина терялась (printf %s в юните), dunst не перезапускался после выхода"
status: resolved
date: 2026-12-13
---

# INC-29 — «Сторож шлюза: сбой (exit 1) · нет данных»

Обращение владельца 13.12: «кто ловит и обрабатывает эти ошибки?» (скриншот алерта
`Сторож шлюза: сбой (exit 1)` / `нет данных`).

## Цепочка (кто ловит и кто обрабатывает)

```
watch.timer (каждые 30 мин)
  → watch.service
      → ~/Projects/OpenCode-Vault/tools/key-rotator/watch.py   (smoke алиасов, health-строка)
      → ~/dotfiles/tools/model-watch/watch-summary.py          (JSON → одна строка)
      → notify-send (dunst)                                    (показ владельцу)
```

`exit 1` — штатная находка (`DEGRADED`/`ERROR`), а не сбой сторожа: в юните стоит
`SuccessExitStatus=0 1`. Автоматической обработки нет — сторож наблюдает, решение
принимает Ротатор/ИЦ.

## Дефект 1: сводка всегда «нет данных»

**Symptom.** `watch-alert: exit=1 нет данных` — за неделю **305 раз, и ни одного
раза со статусом**.

**Repro.** `journalctl -t watch-alert --since "7 days ago" | grep -c "нет данных"`
→ 305; `grep -c "статус:"` → 0. Ручной прогон `watch.py` печатает корректный JSON
(2919–3024 байта), `watch-summary.py` на нём даёт полную строку.

**Root cause.** В `watch.service` стояло `printf "%s" "$out"`. systemd раскрывает
`%s` как спецификатор «оболочка пользователя» → `/bin/sh` получал
`printf "/usr/bin/zsh" "$out"`, и в `watch-summary.py` уходил путь оболочки вместо
JSON. `json.loads` падал → «нет данных».

Доказательство: `systemctl --user show watch.service -p ExecStart` до фикса показывал
`printf "/usr/bin/zsh"`; после — `printf "%s"`.

**Fix.** `printf "%%s"` + комментарий в юните (чтобы не повторилось).

**Evidence.** Боевой прогон 13.12 11:47:58:
`exit=1 статус: DEGRADED | упавшие: нет | медленные: нет | классы: {}`.

## Дефект 2: уведомление не показывалось

**Symptom.** `Failed to show notification: GDBus.Error:org.freedesktop.DBus.Error.
NameHasNoOwner: ... org.freedesktop.Notifications ... unit failed` — с 10:28 до
11:28 повторялось каждый прогон.

**Root cause.** `dunst.service` завершился с кодом **0/SUCCESS** (данные: `systemctl
status` → `Main PID ... code=exited, status=0/SUCCESS`), а в юните стоял
`Restart=on-failure` — успешный выход не перезапускается. Канал мёртв, `notify-send`
падает в пустоту; D-Bus-активация не спасает (она сломана, см. INC-26).

**Fix.** `Restart=always`, `RestartSec=3s`, `StartLimitIntervalSec=0`.

**Evidence.** `notify-send` → rc=0; после `kill -TERM` dunst поднялся сам
(pid 1098579 → 1099048), `is-active` = active.

## Status

`resolved` — оба дефекта закрыты, проверены живым прогоном.
Юниты в репозитории (`~/dotfiles/systemd/.config/systemd/user/`), stow-симлинки.
