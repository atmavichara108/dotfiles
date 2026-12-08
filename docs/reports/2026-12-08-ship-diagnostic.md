---
type: Report
title: "Диагностика Корабля — 2026-12-08"
date: 2026-12-08
method: "скилл goal-loop (цель → пункты → evidence → маркер)"
status: complete
---

# Диагностика Корабля — 2026-12-08

Прогон выполнен по скиллу `goal-loop`: цель поставлена, 8 пунктов, каждый взят
в работу до начала и закрыт с evidence, финал — `LOOP-DONE` (8/8).

## Итог одной строкой

Контур жив: systemd без падений, механика едина (28/28), но **корневой диск на
94%** (свободно 3,8 ГБ) и **173 инцидента за сутки** — это два действия, которые
стоят выше остальных.

## 1. Ресурсы — главный риск

| Ресурс | Факт | Оценка |
|---|---|---|
| `/` (nvme0n1p8, 58G) | занято 51G, **свободно 3,8G (94%)** | критично |
| `/home` (nvme0n1p9, 230G) | занято 156G, свободно 63G (72%) | нормально |
| Память | 10G из 15G, доступно 5,2G | нормально |
| Load average | 4,4 / 4,9 / 4,4 при 8 ядрах | заметно, не аварийно |

Что занимает `/`:

```
/usr                 30 ГБ
/var                 11,6 ГБ   ← из них pacman cache 6,7 ГБ + журнал 4,0 ГБ
/opt                  3,1 ГБ
```

Что занимает состояние в домашнем каталоге:

```
~/.local/share/opencode/gliclass-venv   5,8 ГБ  (venv, пересобираемый)
~/.local/share/opencode/opencode.db     2,3 ГБ
~/.local/share/opencode/worktree        913 МБ
```

**Освобождается без потерь (нужен root — команды владельцу):**

```
sudo paccache -rk2          # кэш pacman: держать 2 последние версии (вернёт ~5 ГБ)
sudo journalctl --vacuum-size=500M   # журнал 4 ГБ → 0,5 ГБ
```

После этого на `/` будет ориентировочно 9–10 ГБ свободных вместо 3,8 ГБ.
`gliclass-venv` в `~/.local/share/opencode` — чужой venv на 5,8 ГБ: если он не
используется, удаление вернёт место на `/home`, но это решение владельца.

## 2. Инциденты за 24 часа — 173

```
tool-fail          87
provider-quota     55   (в основном 429)
provider-timeout   20
unknown            10
permission-blocked  1
```

По проектам: `OpenCode-Vault` — 147, `dotfiles` — 26.
Самая частая подсказка — `tool-exec-error` (66), затем `provider-quota-429` (55).

Чтение: это не «мёртвый провайдер», а квоты и ошибки инструментов в основном в
одном проекте. Нужен разбор по `correlation_id` — отдельная задача, если владелец
скажет.

## 3. Ожидания — 4 просроченных

| ID | Держатель | Возраст | Что |
|---|---|---|---|
| `efbdd574` | ses_ecb58b3… | 476 ч | openscreen: исследование и оценка возможностей |
| `fd4fed3a` | ses_e4bbf93… | 413 ч | слово владельца: публикация кворка №10 |
| `fd992382` | ses_e4bbf93… | 412 ч | то же |
| `fdfdf917` | ses_e4bbf93… | 410 ч | то же |

Два хвоста: openscreen-линия и три дубля по кворку №10. Три дубля стоит свести
в один — это к ЦУ/держателю.

## 4. Systemd — чисто

`list-units --state=failed` → 0 юнитов. Таймеры идут по расписанию
(wake-sweep, watch-logs, proxy-healthcheck, doctrine-flush, freela-kwork-mail).

## 5. Провайдеры

- `rotator/latest.json`: `providers: []` — это **ожидаемо**: старый зонд очищен
  после вывода justwoker/linaliapi, новых провайдеров в нём нет.
- Живой пул (`control-plane/routing/pool.json`): 5 провайдеров —
  `opencode`, `opencode-go`, `nvidia`, `amd-radeon`, `zai`.
- Сбои по квотам (55 за сутки) — это про пул, а не про мёртвые хосты.

## 6. Git

| Репо | Ветка | Грязных | Расхождение |
|---|---|---|---|
| dotfiles | main | 11 | позади origin на 4 |
| OpenCode-Vault | task/model-cards-20261208 | 14 | без upstream-трекинга |
| dv-hub | main | 2 | синхронно |
| serp | task/install-simplify-115 | 0 | — |
| mail-hub | main | 0 | синхронно |
| recruiting-hr | master | 0 | — |

Грязные файлы в dotfiles — чужие незакоммиченные правки активных сессий
(по канону не трогаются, живут до их коммита). `dotfiles` отстаёт от origin на
4 коммита — подтянуть перед своей следующей выкладкой.

## 7. Инбоксы — 24 письма в 6 сессиях

```
13  ses_ecb58b307ffeqrigRxoUEWoXZs   (openscreen-линия)
 4  ses_e68e4eb9dffe9odzQJRgs7WgAi
 2  ses_spe11s2026no7Chair01
 2  ses_ed5fcec4effeZKwSoEmMe6Swlk
 2  ses_e8UjUKqF812mPjPYs0AfEoo
 1  ses_eceb23a71ffeJO9QnFou8VngZC
```

Самая крупная очередь — у openscreen-линии (13). Не мой адресат: сигнал их
держателю/ЦУ, не мне.

## 8. Механика (loop + goal)

`python3 ~/dotfiles/tools/goal/ship-check.py` → **PASS 28/28**, код 0.
Скилл `goal-loop` виден всем агентам (`~/.config/opencode/skills/goal-loop/SKILL.md`),
содержит протокол: `item start` → `--evidence` → маркеры, возобновление, `model-fail`.

## Приоритеты

1. **Диск `/` 94%** — освободить 6,7 ГБ кэша pacman и 3,5 ГБ журнала (команды выше, нужен root).
2. **173 инцидента за сутки** — разбор по `correlation_id`, прежде всего `tool-exec-error` (66) в Vault.
3. **4 просроченных ожидания** — openscreen 476 ч и три дубля кворка №10.
4. **dotfiles позади origin на 4** — синхронизировать перед следующей работой.
5. **gliclass-venv 5,8 ГБ** — решение владельца: нужен ли он на `/home`.

## Evidence

- `df -h`, `free -h`, `uptime`, `du -x -d1 /`, `du -sh` по каталогам состояния.
- Подсчёт инцидентов: `pending/*.json` новее 24 ч, `error_class` и `project_slug`.
- `waits.py overdue`, `systemctl --user list-units --state=failed`, `list-timers`.
- `git status --porcelain` и `rev-list` по 6 репозиториям.
- `ship-check` — PASS 28/28 (включая проверку скилла).
