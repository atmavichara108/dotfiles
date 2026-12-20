# INC-36: Aquilum AppImage не запускается (SIGABRT) — несовместимая пара libxkbcommon

- **Дата:** 2026-12-20
- **Статус:** обход применён (локально); первопричина — в упаковке AppImage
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

## Fix (обход)

1. Wrapper `~/.local/bin/aquilum`:
   `exec env LD_PRELOAD=/usr/lib/libxkbcommon.so.0 <AppImage> "$@"` —
   системный `libxkbcommon.so.0` 1.13.3 грузится первым и удовлетворяет и dlopen,
   и зависимость `libxkbcommon-x11`.
2. Desktop-интеграция `~/.local/share/applications/appimagekit_88c114cb19f15ec872292c40054f6c68-Aquilum.desktop`:
   `Exec`/`TryExec` → `/home/rudra/.local/bin/aquilum` (бэкап `.bak-20261220`),
   `update-desktop-database` rc=0.

Альтернатива (проверена): распаковать AppImage и удалить бандловый
`usr/lib/libxkbcommon.so.0` — тогда грузится системный, окно появляется.

## Evidence

- `LD_DEBUG=libs` → `calling init: .../squashfs-root/usr/lib/libxkbcommon.so.0` + `/usr/lib/libxkbcommon-x11.so.0`
- `LD_PRELOAD=/usr/lib/libxkbcommon.so.0 AppImage` → окно `aquilum-app.aquilum-app «Aquilum»` в `wmctrl -lx`, процесс живёт
- extracted-вариант с удалённым бандловым `libxkbcommon.so.0` → окно есть
- `gtk-launch appimagekit_88c114cb19f15ec872292c40054f6c68-Aquilum.desktop` → окно есть, процесс `aquilum-app` жив через 10 с
- `coredumpctl info 773927` → SIGABRT, `libxkbcommon-x11.so.0` → `__assert_fail`

## Примечание

Обход привязан к имени файла AppImage (`..._0.4.5_...`); при обновлении Aquilum
переинтеграция AppImageLauncher перезапишет `.desktop` и нужен будет повторный
обход (или фикс в апстриме: не бандлить xkbcommon или бандлить пару
xkbcommon + xkbcommon-x11 одной версии).
