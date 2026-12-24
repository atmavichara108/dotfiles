# Операция «ОМ» — что взяли у Omarchy и как этим пользоваться

Слово владельца (24.12): «Бери в работу все 9. не останавливай цикл пока не закончишь.
Отчитываться не нужно пока я сам не спрошу. Назовем операция «ОМ».»
Manjaro остаётся; у Omarchy берём идеи, а не дистрибутив.

Пакет dotfiles: `om/` → `~/.local/bin/om-*` (`om-*` симлинки на `~/dotfiles/om/.local/bin/`).
Сгенерированные файлы темы: `~/.config/om/*` (не в git), `~/.cache/om/*`,
`~/.config/btop/themes/wal.theme`, `~/.config/bat/themes/om.tmTheme`.
Состояние: `~/.local/state/om/` (theme.json, updates.json, snapshots/, restore/).

## 1. Единая тема — `om-theme`

Обмен: обои → палитра pywal (`wal -i ... --cols16`) → все слои:
qtile (restart), alacritty (`[general].import` → `~/.config/om/alacritty-colors.toml`),
rofi (`@import ~/.config/om/rofi-colors.rasi`), dunst (`dunst -conf ~/.cache/om/dunstrc`),
btop (`themes/wal.theme`), tmux (`source-file ~/.config/om/tmux-colors.conf`),
gtk3/4 (`@import file:///home/rudra/.config/om/gtk-colors.css`),
nvim (`config/autocmds.lua` грузит `~/.config/om/nvim-theme.lua`),
bat (`om.tmTheme` + `bat cache --build`).

```bash
om-theme pick      # rofi: обои с превью-иконками
om-theme random    # случайные обои
om-theme set IMG   # конкретный файл
om-theme apply     # переприменить слои из текущей палитры (без смены обоев)
om-theme list      # список обоев
om-theme current   # текущая тема + палитра (json)
```
Горячие клавиши (все работают поверх TUI, ввод в терминал не нужен):
`Super+F1` — **меню действий** (выбор строки запускает команду: тема, снапшот,
обновления, OSD, блокировка, + команды/подсказки TUI из helpctl),
`Super+F2` — оверлей **всех хоткеев** (TUI + система),
`Super+F5` — случайные обои, `Super+F7` — выбор темы, `Super+F9` — меню корабля,
`Super+F12` — Large-OSD: текущая громкость/яркость/mute.

## 2. Единое меню корабля — `om-menu`

`Super+F9` (или `om-menu`): rofi-меню верхнего уровня — тема/обои, снапшот,
обновления, сервисы systemd --user, прокси-статус, горячие клавиши, документация ОМ,
«Агент в проекте» (alacritty+tmux+opencode), блокировка, меню сессии.
`om-menu --print` — список пунктов; `om-menu --action <key>` — вызвать пункт.

## 3. Снапшоты перед обновлением — `om-snapshot`

Что внутри: `meta.json` (ts, dotfiles origin/main, счётчики), `packages-explicit.txt`
(`pacman -Qe`), `packages-foreign.txt` (`pacman -Qm`), `config.tar.gz` (qtile,
alacritty, dunst, rofi, gtk-3.0/4.0, btop, bat, nvim, om, wal, wallust, .tmux.conf, .zshrc).

```bash
om-snapshot create [--tag pre-update]
om-snapshot list [--json]
om-snapshot show ID
om-snapshot restore ID [--to DIR]   # распаковывает в DIR (по умолч. ~/.local/state/om/restore/<id>); ~ не перезаписывает
om-snapshot prune [--keep N]        # по умолчанию храним 10
```
Перед обновлением системы (pacman) — привычка: `om-snapshot create --tag pre-update`
(или пункт меню). Откат — вручную из распакованного каталога. Автоматический хук
pacman — вне зоны ИЦ (/etc); при желании владелец добавляет вызов.

## 4. Веб-приложения — `om-webapp`

```bash
om-webapp https://example.com --name "Имя" --icon chromium [--dry-run]
om-webapp --list
om-webapp --remove <slug>
```
Пишет `~/.local/share/applications/om-webapp-<slug>.desktop`:
`Exec=chromium-happ --app=<url> --class=om-webapp-<slug>` (наш HAPP-прокси паттерн).

## 5. Политика простоя — `om-idle`

`om-idle.service` (systemd --user, Restart=always) — раз в `poll_sec` (15с) читает
XScreenSaver idle (ctypes libX11/libXss). Правило: dim (1800с = 30 мин) → lock (10800с = 3 ч,
`/usr/local/bin/lock.sh`) → suspend (по умолчанию ВЫКЛ, `suspend_sec=0`).
Исключения (`busy`): файл `~/.local/state/om/idle-hold`, звук (pactl sink-input RUNNING),
процессы `busy_procs` (ffmpeg/makepkg/paru/yay/make/gcc), loadavg > 2×CPU — тогда
яркость возвращается и состояние сбрасывается.
Конфиг: `~/.config/om/idle.json` (перекрывает умолчания).
```bash
om-idle check     # idle_ms, busy, конфиг
om-idle selftest  # 7 проверок правила
```

## 6. Сводка обновлений — `om-updates`

`om-updates` — только чтение: `checkupdates` (официальные репы) + `paru -Qua`
(AUR; fallback `yay`); пишет `~/.local/state/om/updates.json`, печатает список.
`--notify` — dunstify-строка «Обновления»; `--quiet` — для таймера; `--json`.
`om-updates.timer` (systemd --user) — 2 раза в сутки (OnBootSec=5min, OnUnitActiveSec=12h).
Ничего не устанавливает — установка обновлений на стороне владельца.

## 7. Шпаргалка горячих клавиш — `om-cheatsheet`

Автогенерация из `~/dotfiles/qtile/.config/qtile/keys.py` (все `Key(...)`/`KeyChord(...)`
с `desc`) + записи helpctl-реестра с `hint`, которых нет среди сочетаний.
Пишет `~/.cache/om/cheatsheet.md`; без аргументов — оверлей в rofi dmenu (переопределить
`-theme-str`); `--print` — текст; `--json` — массив. `Super+F1`.
(Перестройка реестра helpctl остаётся отдельной командой `helpctl keys` — не дублируем.)

## 8. Единый OSD — `om-osd`

Обёртки для мультимедиа-клавиш (`Super+...` не нужны, XF86): `om-osd volume up|down|mute`,
`om-osd brightness up|down`, `om-osd mic toggle`; показывает `dunstify` с value-bar
(tag osd, replace id 9001); `--dry-run` — только печать. Keys.py переведены на om-osd.

## 9. Провижининг-чек — `om-bootstrap`

Read-only чек машины: бинарники (alacritty/rofi/dunst/picom/wal/...), AUR-хелпер,
каталоги, stow-ссылки (что симлинки ведут в dotfiles), сгенерированные файлы темы,
systemd-юниты `dunst.service`, `om-idle.service`, `om-updates.timer`.
```bash
om-bootstrap         # только не-PASS строки + ИТОГ
om-bootstrap --json  # полный отчёт
```
После переноса/переустановки: `stow om`, `om-theme apply`, включить юниты.

## Быстрый чек «ОМ» работает

```bash
om-bootstrap                       # нет FAIL (WARN — сгенерированные файлы до om-theme apply)
om-theme apply                     # переприменить слои
om-cheatsheet --print | head       # шпаргалка собирается
om-updates --quiet                 # state обновлён
om-snapshot create --tag check     # снапшот создаётся
om-idle selftest                   # PASS
```
