# Каталог скиллов Корабля

Синтез: 2026-12-21T23:30. Источник: `docs/skills/catalog.json` (генерируется `tools/skills/catalog.py`, руками не править).

> **Держатель каталога:** Spellmaster (кафедра заклинаний).
> **Инфраструктура:** ИЦ — генерация, проверка видимости (`ship-check`), исполнение правок.

## Сводка

- **global** — 9: `book-to-skill`, `crm-canon`, `goal-loop`, `tg`, `tsu-comms`, `tsu-coordination`, `tsu-ministry`, `tsu-status`, `tsu-synthesis`
- **dotfiles** — 9: `code-over-doc`, `goal`, `letters-communication`, `parallel-coordination`, `parallel-sessions`, `spec-driven-dev`, `spec-first`, `tree-hygiene`, `waits-registry`
- **vault** — 4: `capability-routing`, `capture`, `decision-queue`, `spec-write-routing`
- **ssa** — 4: `bootstrap-assess`, `cross-status`, `module-registry`, `portfolio-registry`
- **ekstasis** — 1: `literary-workflow`

## Инвентарь по слоям

| слой | скилл | статус | владелец | описание | sha256/12 | размер | коммит |
|---|---|---|---|---|---|---|---|
| global | `book-to-skill` | не объявлено | не объявлено | "Converts books and documents into structured agent skills from local files (PDF | `29b3984d315e` | 31649 | — |
| global | `crm-canon` | рабочий | кафедра заклинаний (Spellmaster) | Вести СРМ по канону — поведение контура, доступы и рутины, применимые к любому и | `92f6c0589fa7` | 20487 | — |
| global | `goal-loop` | рабочий | кафедра заклинаний (Spellmaster) | Работа пунктами по цели — обязательный протокол для любой задачи от трёх шагов,  | `0c9d655ed8c1` | 5120 | — |
| global | `tg` | рабочий | кафедра заклинаний (Spellmaster); база — ЦУ | Telegram-грамотность агентов — только через брокер (файл сессии не трогать), чте | `e4cc3df8da29` | 4048 | — |
| global | `tsu-comms` | рабочий | Центральный Узел (ЦУ) | Сверхнавык ЦУ №2 «Коммуникация/отладка» — мандат ведомству, калибровка адресов,  | `74ce17e295d4` | 1799 | — |
| global | `tsu-coordination` | рабочий | Центральный Узел (ЦУ) | Сверхнавык ЦУ №5 «Координация сложносоставных действий 3+ ведомств» — мультиведо | `1f2061e6e53a` | 1962 | — |
| global | `tsu-ministry` | рабочий | Центральный Узел (ЦУ) | Сверхнавык ЦУ №4 «Модернизация и создание ведомств» — калибровка ведомств/отдело | `84fb685c5f03` | 1813 | — |
| global | `tsu-status` | рабочий | Центральный Узел (ЦУ) | Сверхнавык ЦУ №1 «Статус» — сводка живых линий Корабля: что работает, что ждёт с | `e2a99da3321b` | 838 | — |
| global | `tsu-synthesis` | рабочий | Центральный Узел (ЦУ) | Сверхнавык ЦУ №3 «Сведение + реестр решений + конфликты» — канонизация слов влад | `8224e9084e03` | 2076 | — |
| dotfiles | `code-over-doc` | рабочий | кафедра заклинаний (Spellmaster) | Канон против факта (Р-121) — если документация (включая AGENTS.md и любой канон) | `b21691dd2462` | 2488 | c1549eb 2026-11-08 |
| dotfiles | `goal` | рабочий | кафедра заклинаний (Spellmaster) | Указатель на канон цели — скилл goal-loop в общем слое (~/.config/opencode/skill | `e2b7e2f9d5c4` | 1981 | 648bc03 2026-12-08 |
| dotfiles | `letters-communication` | рабочий | кафедра заклинаний (Spellmaster) | Письма-коммуникации Корабля — формат письма по Р-090, линт-гейт перед отправкой  | `f961eab8b733` | 2614 | a9e952d 2026-11-08 |
| dotfiles | `parallel-coordination` | рабочий | кафедра заклинаний (Spellmaster) | Держать общий такт работы — почта (ship-mail), ожидания (waits), сбой-захват (bu | `14d8eeb6c2e8` | 4375 | 648bc03 2026-12-08 |
| dotfiles | `parallel-sessions` | рабочий | УАС (файл создан ОШ 11.11) | Развести сессии по адресам — peer-registry адресация, tree-hygiene чужие правки  | `e32bb327ea9e` | 2101 | e38b642 2026-11-11 |
| dotfiles | `spec-driven-dev` | рабочий | кафедра заклинаний (Spellmaster) | Вести реализацию от спеки — спецификация → приёмка → вердиктор. Каждая реализаци | `25343991361c` | 4186 | 04e520d 2026-12-08 |
| dotfiles | `spec-first` | рабочий | УАС (файл создан ОШ 11.11) | Найти спеку перед работой — /spec канон, spec-home резолв, BLOCKED без fallback. | `7c6743b9cff8` | 1726 | e38b642 2026-11-11 |
| dotfiles | `tree-hygiene` | рабочий | dotfiles (sysop) | Чистое рабочее дерево при параллельной работе в dotfiles — одна task-ветка = оди | `fe8b7ea098fd` | 2589 | be60b60 2026-09-30 |
| dotfiles | `waits-registry` | рабочий | кафедра заклинаний (Spellmaster) | Реестр ожиданий Корабля — waits.py (add/done/list/overdue/ping), TTL, пинки, дед | `2f74012e7375` | 2749 | a9e952d 2026-11-08 |
| vault | `capability-routing` | рабочий | волт / ЦУ | Маршрутизация именованных возможностей — подсказки, каким путём вести возможност | `aa2ee7ba72e7` | 3952 | — |
| vault | `capture` | рабочий | волт | Извлечение постов из Telegram-группы @inbox_tools по теме и их классификация. Ис | `fa6e30eb10d6` | 6834 | — |
| vault | `decision-queue` | рабочий | волт | Очередь решений — создать, показать, закрыть карточку дилеммы. Использовать, ког | `9f16d2c8d8fc` | 4311 | — |
| vault | `spec-write-routing` | рабочий | волт | Написать спеку проекта — когда пользователь просит исполнительную спеку для назв | `0b8bd49fb7d1` | 1204 | — |
| ssa | `bootstrap-assess` | рабочий | SSA | Оценка reuse при заводе нового продукта — что переиспользуется из module-registr | `0f4f09c910e4` | 551 | — |
| ssa | `cross-status` | рабочий | SSA | Кросс-продуктовый свод — статусы, роадмап, задачи, решения, проблемы, техдолг. Ч | `b6e37332a823` | 518 | — |
| ssa | `module-registry` | рабочий | SSA | Реестр переиспользуемых модулей и версий их схем. Использовать при оценке reuse  | `fdec3ce45268` | 455 | — |
| ssa | `portfolio-registry` | рабочий | SSA | Читать и обновлять реестр портфеля SSA — какие продукты, где repo, где spec-home | `745f009f512a` | 593 | — |
| ekstasis | `literary-workflow` | рабочий | Ekstasis | Детерминированный workflow Ekstasis: когда куратор сохраняет отчёт чтеца или кри | `beafca21d57f` | 2259 | — |

## Инструменты (приборы кафедры)

| прибор | путь | роль | sha256/12 |
|---|---|---|---|
| `ship-check` | `~/dotfiles/tools/goal/ship-check.py` | гейт механики (41 проверка: regime verify) | `ce01470032a0` |
| `run-daily` | `~/dotfiles/tools/toolbelt/run-daily.py` | единый прогон приборов кафедры | `d7040d83964f` |
| `canon-cite-check` | `~/dotfiles/tools/skills/canon-cite-check.py` | ссылки канона по слоям | `1e262f1554d4` |
| `crm-canon-verify` | `~/dotfiles/tools/skills/crm-canon-verify.py` | пять гейтов + selftest | `cca5888897cf` |
| `catalog` | `~/dotfiles/tools/skills/catalog.py` | генератор каталога скиллов | `86872ae12a8e` |
| `pilot-cut` | `~/dotfiles/tools/skills/pilot-cut.py` | срез телеметрии скиллов | `101bfaaab413` |
| `l9-summary` | `~/dotfiles/tools/lab/l9-summary.py` | сводка журнала лаборатории | `1a0bda7c5fef` |
| `s9-freeze` | `~/dotfiles/tools/skills/s9-freeze.py` | заморозка номеров протокола | `913ad7a33338` |
| `ship-mail` | `~/dotfiles/tools/ship-mail/ship-mail.sh` | почта Корабля + ack-свидетельство | `faefebb434b2` |

## Ссылки вместо копий (мёртвые проекты)

- `~/Projects/dotfiles-tasks/agents-a-20261020/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/agents-a-fix-20261020/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/i53-lineage-20261016/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/mcode-launcher-20261101/.opencode/skills/goal` → `/home/rudra/dotfiles/.opencode/skills/goal`
- `~/Projects/dotfiles-tasks/mcode-launcher-20261101/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/obsidian-servant-20261021/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/rudr-a2-20261021/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
- `~/Projects/dotfiles-tasks/todo-exp-20261020/.opencode/skills/tree-hygiene` → `/home/rudra/dotfiles/.opencode/skills/tree-hygiene`
