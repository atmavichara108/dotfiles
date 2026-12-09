# Каталог скиллов Корабля

Синтез: 2026-12-09T17:21. Источник: `docs/skills/catalog.json` (генерируется `tools/skills/catalog.py`, руками не править).

> **Держатель каталога:** Spellmaster (кафедра заклинаний).
> **Инфраструктура:** ИЦ — генерация, проверка видимости (`ship-check`), исполнение правок.

## Сводка

- **global** — 7: `goal-loop`, `tg`, `tsu-comms`, `tsu-coordination`, `tsu-ministry`, `tsu-status`, `tsu-synthesis`
- **dotfiles** — 9: `code-over-doc`, `goal`, `letters-communication`, `parallel-coordination`, `parallel-sessions`, `spec-driven-dev`, `spec-first`, `tree-hygiene`, `waits-registry`
- **vault** — 4: `capability-routing`, `capture`, `decision-queue`, `spec-write-routing`
- **ssa** — 4: `bootstrap-assess`, `cross-status`, `module-registry`, `portfolio-registry`
- **ekstasis** — 1: `literary-workflow`

## Инвентарь по слоям

| слой | скилл | описание | sha256/12 | размер | коммит |
|---|---|---|---|---|---|
| global | `goal-loop` | Работа пунктами по цели — обязательный протокол для любой задачи от трёх шагов, длинной работы, обще | `0c9d655ed8c1` | 5120 | — |
| global | `tg` | Telegram-грамотность агентов — только через брокер (файл сессии не трогать), чтение/отправка/топики/ | `e4cc3df8da29` | 4048 | — |
| global | `tsu-comms` | Сверхнавык ЦУ №2 «Коммуникация/отладка» — мандат ведомству, калибровка адресов, диагностика канала p | `74ce17e295d4` | 1799 | — |
| global | `tsu-coordination` | Сверхнавык ЦУ №5 «Координация сложносоставных действий 3+ ведомств» — мультиведомственные контуры: р | `1f2061e6e53a` | 1962 | — |
| global | `tsu-ministry` | Сверхнавык ЦУ №4 «Модернизация и создание ведомств» — калибровка ведомств/отделов/переездов по модел | `84fb685c5f03` | 1813 | — |
| global | `tsu-status` | Сверхнавык ЦУ №1 «Статус» — сводка живых линий Корабля: что работает, что ждёт слова владельца, блок | `e2a99da3321b` | 838 | — |
| global | `tsu-synthesis` | Сверхнавык ЦУ №3 «Сведение + реестр решений + конфликты» — канонизация слов владельца, ведение реест | `8224e9084e03` | 2076 | — |
| dotfiles | `code-over-doc` | Канон против факта (Р-121) — если документация (включая AGENTS.md и любой канон) противоречит сущест | `b21691dd2462` | 2488 | c1549eb 2026-11-08 |
| dotfiles | `goal` | Указатель на канон цели — скилл goal-loop в общем слое (~/.config/opencode/skills/goal-loop/SKILL.md | `e2b7e2f9d5c4` | 1981 | 648bc03 2026-12-08 |
| dotfiles | `letters-communication` | Письма-коммуникации Корабля — формат письма по Р-090, линт-гейт перед отправкой (lint_letter.py), до | `f961eab8b733` | 2614 | a9e952d 2026-11-08 |
| dotfiles | `parallel-coordination` | Держать общий такт работы — почта (ship-mail), ожидания (waits), сбой-захват (bugfix-capture), флеш- | `14d8eeb6c2e8` | 4375 | 648bc03 2026-12-08 |
| dotfiles | `parallel-sessions` | Развести сессии по адресам — peer-registry адресация, tree-hygiene чужие правки через tree-cop, авто | `e32bb327ea9e` | 2101 | e38b642 2026-11-11 |
| dotfiles | `spec-driven-dev` | Вести реализацию от спеки — спецификация → приёмка → вердиктор. Каждая реализация идёт от утверждённ | `25343991361c` | 4186 | 04e520d 2026-12-08 |
| dotfiles | `spec-first` | Найти спеку перед работой — /spec канон, spec-home резолв, BLOCKED без fallback. Использовать при лю | `7c6743b9cff8` | 1726 | e38b642 2026-11-11 |
| dotfiles | `tree-hygiene` | Чистое рабочее дерево при параллельной работе в dotfiles — одна task-ветка = один сюжет, до смены ве | `fe8b7ea098fd` | 2589 | be60b60 2026-09-30 |
| dotfiles | `waits-registry` | Реестр ожиданий Корабля — waits.py (add/done/list/overdue/ping), TTL, пинки, дедлайны, пришивка писе | `2f74012e7375` | 2749 | a9e952d 2026-11-08 |
| vault | `capability-routing` | Scoped routing guidance for named capabilities. | `e20941915a81` | 3895 | — |
| vault | `capture` | Извлечение постов из Telegram-группы @inbox_tools по теме и их классификация. Использовать когда пол | `fa6e30eb10d6` | 6834 | — |
| vault | `decision-queue` | "Decision queue management: create, list, resolve dilemma cards. Use when permission blocked, UNROUT | `939c02cd2c87` | 4289 | — |
| vault | `spec-write-routing` | Use when the user asks to write or create an execution spec for a named project; route the file to t | `4cb51248d2ba` | 1201 | — |
| ssa | `bootstrap-assess` | Оценка reuse при заводе нового продукта — что переиспользуется из module-registry. Только анализ и п | `0f4f09c910e4` | 551 | — |
| ssa | `cross-status` | Кросс-продуктовый свод — статусы, роадмап, задачи, решения, проблемы, техдолг. Читает product-репо т | `b6e37332a823` | 518 | — |
| ssa | `module-registry` | Реестр переиспользуемых модулей и версий их схем. Использовать при оценке reuse и контроле версий ко | `fdec3ce45268` | 455 | — |
| ssa | `portfolio-registry` | Читать и обновлять реестр портфеля SSA — какие продукты, где repo, где spec-home. Использовать при л | `745f009f512a` | 593 | — |
| ekstasis | `literary-workflow` | Детерминированный workflow Ekstasis: когда куратор сохраняет отчёт чтеца или критика, применяет отме | `beafca21d57f` | 2259 | — |

## Ссылки вместо копий (мёртвые проекты)

- `~/Projects/dotfiles-tasks/agents-a-20261020/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/agents-a-fix-20261020/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/i53-lineage-20261016/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/mcode-launcher-20261101/.opencode/skills/goal` → `/home/rudra/dotfiles/.opencode/skills/goal`
- `~/Projects/dotfiles-tasks/mcode-launcher-20261101/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/obsidian-servant-20261021/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/rudr-a2-20261021/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/todo-exp-20261020/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
