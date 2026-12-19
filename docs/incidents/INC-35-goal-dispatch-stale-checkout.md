# INC-35: goal-dispatch.timer падает каждые 120с — живой checkout `~/dotfiles` не содержит `dispatch.py`

- **Дата:** 2026-12-19
- **Статус:** исправлено точечно 15:56 (ИЦ); полный merge checkout — открыт
- **Область:** systemd user units / общий checkout dotfiles

## Symptom

После `systemctl --user enable --now goal-dispatch.timer` (владелец, 15:47):
`goal-dispatch.service` каждые 120 с падает, `OnFailure=goal-dispatch-fail.service`
падает тем же, `systemctl --user is-system-running` → `degraded`.

## Repro

```
journalctl --user -u goal-dispatch.service -n 5 --no-pager
# python3[58771]: /usr/bin/python3: can't open file
#   '/home/rudra/dotfiles/tools/goal/dispatch.py': [Errno 2] No such file or directory
ls /home/rudra/dotfiles/tools/goal/
# dispatch.py отсутствует (есть goal.py, merge-to-main.sh, ship-check.py)
git -C /home/rudra/dotfiles branch --show-current
# task/tg-broker-fd-leak-20261218  (HEAD 9fd9ca7, 12:02 — до merge 568ae50)
git -C /home/rudra/dotfiles ls-tree -r --name-only origin/main tools/goal/
# tools/goal/dispatch.py — есть в origin/main (merge 568ae50, 13:03)
```

## Root cause

Живой checkout `~/dotfiles` (и stow-симлинки `~/.config/systemd/user/*` для
`wake-sweep.*`) стоит на ветке ИЦ `task/tg-broker-fd-leak-20261218` с 156 чужими
незакоммиченными путями; merge goal-loop dispatcher (`568ae50`) ушёл в
`origin/main`, но живое дерево его не содержит. Юниты `goal-dispatch*.service`
запускают `%h/dotfiles/tools/goal/dispatch.py` → файла нет → rc=2 → OnFailure rc=2.

Дополнительный дефект: симлинки четырёх юнитов (`goal-dispatch.service`,
`goal-dispatch-fail.service`, `goal-dispatch.timer`, `timers.target.wants/goal-dispatch.timer`)
указывают на эпизодический worktree
`/home/rudra/Projects/dotfiles-tasks/goal-loop-dispatcher-20261219/...`, а не на
`~/dotfiles/...`; при удалении worktree юниты развалятся.

Ошибка evidence ИЦ в письме `2542f298b92a`: «в базе есть
`/home/rudra/dotfiles/tools/goal/dispatch.py`» проверено по git-объекту
`origin/main`, а не по рабочему дереву (там его нет).

## Fix (план)

1. Синхронизировать общий checkout с `origin/main` (merge в ветку ИЦ или
   переключение на обновлённый `main` после разбора чужих правок) — зона ИЦ.
2. Перевязать 4 симлинка юнитов с worktree на `~/dotfiles/systemd/...`.
3. До синхронизации владельцу: `systemctl --user disable --now goal-dispatch.timer`
   (убрать шум падений); после — `systemctl --user daemon-reload` и включить снова.

## Evidence

- `journalctl --user -u goal-dispatch.service` — 15:47:06 rc=2, «can't open file»
- `journalctl --user -u goal-dispatch-fail.service` — 15:47:06 rc=2, тот же путь
- `systemctl --user list-units --failed` — `goal-dispatch.service`,
  `goal-dispatch-fail.service` failed
- `ls -la ~/.config/systemd/user/goal-dispatch*` — симлинки на worktree
- `git -C ~/dotfiles rev-list --left-right --count origin/main...HEAD` → 402 / 32

## Resolution (точечно, ИЦ 15:56)

- В живой checkout выложены `tools/goal/dispatch.py` и 4 systemd-юнита из `origin/main`
  (содержимое = `origin/main`, сверено `diff`); ветка/чужие правки не тронуты.
- Симлинки `goal-dispatch.service`, `.timer`, `-fail.service`, `timers.target.wants/goal-dispatch.timer`
  перевязаны на `/home/rudra/dotfiles/systemd/.config/systemd/user/`.
- `systemctl --user daemon-reload` → rc=0; `systemctl --user start goal-dispatch.service` → success.
- Сверка Мастерской: проход по таймеру 15:58:15 → Finished 15:58:16, следующий 16:00:15 (120с);
  `list-units --failed` пусто; `is-system-running=running`; heartbeat `state.json` свежий.
- Открыто: полный merge `origin/main` в checkout — после разбора чужих правок (зона ИЦ).
