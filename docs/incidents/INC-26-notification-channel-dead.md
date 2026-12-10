---
type: Incident
id: INC-26
title: "Канал уведомлений мёртв: dunst не поднимался, notify-send уходил в пустоту молча"
status: fixed
date: 2026-12-10
---

# INC-26 — «Уведомления не доходили: канал всех сторожей был мёртв»

## Symptom

При пробном прогоне нового сторожа ресурсов (`resource-watch`, см.
`docs/reports/2026-12-08-ship-diagnostic.md`) `notify-send` вернул ошибку:

```
Failed to show notification: GDBus.Error:org.freedesktop.DBus.Error.NameHasNoOwner:
Could not activate remote peer 'org.freedesktop.Notifications': unit failed
```

Скрытый масштаб: канал был мёртв не у одного сторожа — **все** критические
уведомления контура (сторож шлюза `watch`, `watch-logs`, будущий
`resource-watch`) не доходили до владельца молча. Обнаружилось случайно:
новый сторож оказался первым, кто попробовал уведомление в этот момент.

## Repro

```
notify-send -u critical "тест" "тест"
# GDBus.Error:org.freedesktop.DBus.Error.NameHasNoOwner ... unit failed
systemctl --user status dunst.service   # inactive (dead), «Loaded: static»
pgrep dunst                              # пусто — процесс не жив
systemctl --user status graphical-session.target  # inactive (dead)
```

## Root cause (две складки)

1. **D-Bus-активация dunst сломана на уровне файла сервиса.** Журнал при входе:

   ```
   dbus-broker-launch: Service file '/usr/share/dbus-1/services/org.knopwob.dunst.service'
   is not named after the D-Bus name 'org.freedesktop.Notifications'.
   dbus-broker-launch: Ignoring duplicate name 'org.freedesktop.Notifications'
   ```

   Имя файла сервиса не совпадает с D-Bus-именем → broker игнорирует файл →
   автоактивация по запросу `org.freedesktop.Notifications` падает (`unit failed`).
2. **Резервный путь тоже мёртв.** `autostart-x11` (qtile-hooks) запускает
   `dunst &` только при старте сессии; процесс к моменту обнаружения не жив,
   а `graphical-session.target` неактивен → статический
   `/usr/lib/systemd/user/dunst.service` (PartOf=graphical-session.target)
   не поднимается. Итого: ни активация, ни юнит — два пути в пустоту.

## Fix

Отдельный user-юнит, независимый от D-Bus-активации и graphical-session.target:

- `systemd/.config/systemd/user/dunst.service` — `Type=simple`,
  `ExecStart=/usr/bin/dunst`, `Restart=on-failure`, `RestartSec=3s`,
  `WantedBy=default.target`; stow-пакет `systemd`.
- Коммит `d14ca27 fix(dunst): устойчивый user-юнит`.

## Evidence

```
systemctl --user enable --now dunst.service   # enabled + active (running)
systemctl --user is-active dunst              # active — пережил перезагрузку 10.12
notify-send -u critical "тест" "тест"          # rc=0, доставлено
```

Перезагрузка сервера 2026-12-10: юнит поднялся сам (`is-active dunst` → active),
дефект устойчивости подтверждён.

## Статус

FIXED 2026-12-10. Хвост (не чинил — вне зоны Mechanic, требует owner-gate/решения):
файл `/usr/share/dbus-1/services/org.knopwob.dunst.service` в `/usr` остаётся
кривым — другие потребители автоактивации уведомлений могут спотыкаться так же;
правка лежит в `/usr` (root), предложена владельцу как опция.