# INC-36: Aquilum AppImage не запускается (SIGABRT) — несовместимая пара libxkbcommon

- **Дата:** 2026-12-20
- **Статус:** обход применён, durable для обновлений (лаунчер + path-юнит); первопричина — в упаковке AppImage
- **Область:** приложения (AppImage), X11/xkbcommon

## Symptom

Владелец скачал `Aquilum_0.4.5_amd64_5eed98f85caa41e3252f233af88af7f5.AppImage`
(~/Applications), сделал исполняемым, интегрировал (AppImageLauncher) и запустил —
окно не появляется, «ноль результата» при повторных запусках.

## Repro

```bash
export DISPLAY=:0 XAUTHORITY=/tmp/xauth_YlAruF
~/Applications/Aquilum_0.4.5_amd64_5eed98f85caa41e3252f233af88af7f5.AppImage
# rc=6
# xkbcommon: ERROR: /usr/share/X11/locale/en_US.UTF-8/Compose:1661:1: unrecognized keysym "dead_hamza" on left-hand side
# aquilum-app: ../libxkbcommon/src/context.c:406: xkb_context_ref: Assertion `ctx->refcnt' failed.
# [appimagelauncher-binfmt-bypass/lib] ERROR: child exited with code 6

coredumpctl list | tail
# Sun 2026-12-20 22:56:10 ... SIGABRT ... /tmp/.mount_AquiluFANokI/usr/bin/aquilum-app
# Sun 2026-12-20 22:57:13 ... SIGABRT ... /tmp/.mount_AquiluOdohpa/usr/bin/aquilum-app
# stack: abort ← __assert_fail ← libxkbcommon-x11.so.0 ← aquilum-app
```

## Root cause

AppImage собран на старой системе и несёт свой `usr/lib/libxkbcommon.so.0`,
но **не несёт** `libxkbcommon-x11.so.0`. AppRun добавляет `$APPDIR/usr/lib` в
`LD_LIBRARY_PATH`, поэтому:

- `libxkbcommon-x11.so.0` берётся системный (`/usr/lib`, 1.13.3, Manjaro);
- его зависимость `libxkbcommon.so.0` резолвится в **старый бандловый** из AppDir;

пара несовместима: старый xkbcommon не знает keysym `dead_hamza` из системного
`/usr/share/X11/locale/en_US.UTF-8/Compose` (xkeyboard-config 2.49) → ошибки разбора
Compose и assertion `xkb_context_ref: Assertion 'ctx->refcnt' failed` → SIGABRT.
Подтверждено `LD_DEBUG=libs`: загружается `.../squashfs-root/usr/lib/libxkbcommon.so.0`
и системный `/usr/lib/libxkbcommon-x11.so.0`.

## Fix (обход, обновлён 20.12 — durable для будущих версий)

1. Лаунчер `~/.local/bin/aquilum` (Python, stdlib; класс `Aquilum`):
   - `newest()` — динамически ищет самый свежий `Aquilum*.AppImage` в
     `~/Applications` (fallback `~/Downloads`), не жёстким путём: обновление
     файла/новое имя версии подхватывается само;
   - `env()` — `LD_PRELOAD=/usr/lib/libxkbcommon.so.0` (системный xkbcommon
     1.13.3 удовлетворяет и dlopen, и зависимость системного xkbcommon-x11);
   - `launch()` — `execve` найденного AppImage с этим окружением;
   - `--sync-desktop` (`sync_desktop()`) — идемпотентно возвращает
     `Exec`/`TryExec` ярлыков `appimagekit_*Aquilum*.desktop` на лаунчер.
2. Desktop-интеграция `~/.local/share/applications/appimagekit_88c114cb19f15ec872292c40054f6c68-Aquilum.desktop`:
   `Exec`/`TryExec` → `/home/rudra/.local/bin/aquilum` (бэкап `.bak-20261220`),
   `update-desktop-database` rc=0.
3. Автолечение после обновлений: `~/.config/systemd/user/aquilum-desktop-sync.path`
   (`PathModified=%h/.local/share/applications`) + `aquilum-desktop-sync.service`
   (`ExecStart=/home/rudra/.local/bin/aquilum --sync-desktop`), enabled
   (`default.target.wants`). Когда AppImageLauncher переинтегрирует новую версию
   и перезапишет ярлык (`Exec` → AppImage), юнит возвращает ярлык на лаунчер.
   Лаунчер сам берёт свежий AppImage (встроенный updater обновляет файл по
   `$APPIMAGE`).

Альтернатива (проверена): распаковать AppImage и удалить бандловый
`usr/lib/libxkbcommon.so.0` — тогда грузится системный, окно появляется.

## Evidence

- `LD_DEBUG=libs` → `calling init: .../squashfs-root/usr/lib/libxkbcommon.so.0` + `/usr/lib/libxkbcommon-x11.so.0`
- `LD_PRELOAD=/usr/lib/libxkbcommon.so.0 AppImage` → окно `aquilum-app.aquilum-app «Aquilum»` в `wmctrl -lx`, процесс живёт
- extracted-вариант с удалённым бандловым `libxkbcommon.so.0` → окно есть
- `gtk-launch appimagekit_88c114cb19f15ec872292c40054f6c68-Aquilum.desktop` → окно есть, процесс `aquilum-app` жив через 10 с
- `coredumpctl info 773927` → SIGABRT, `libxkbcommon-x11.so.0` → `__assert_fail`
- юнит-тесты класса (20.12): выбор свежего AppImage из temp-каталогов
  (Applications приоритетнее Downloads), fallback на Downloads, `LD_PRELOAD`
  в env, `sync_desktop()` — 1 изменение затем 0 (идемпотентно)
- path-юнит: создание `appimagekit_deadbeef0000-Aquilum.desktop` (Exec → AppImage)
  → через 3 с `Exec`/`TryExec` = `/home/rudra/.local/bin/aquilum`;
  in-place перезапись существующего ярлыка → тоже возвращено через 3 с;
  `aquilum-desktop-sync.path` active (waiting), failed units = 0
- свежий запуск через Python-лаунчер: окно Aquilum, `/proc/<pid>/environ` →
  `LD_PRELOAD=/usr/lib/libxkbcommon.so.0`

## Примечание

Апстрим: не бандлить xkbcommon или бандлить пару xkbcommon + xkbcommon-x11
одной версии. Если Aquilum сам починит упаковку — лаунчер остаётся безвредным
(системный xkbcommon API-совместим). Файлы обхода локальные (не в dotfiles):
`~/.local/bin/aquilum`, `~/.config/systemd/user/aquilum-desktop-sync.{path,service}`.
