# EX-20261209-06 — проверка ссылок без слоя даёт 11 ложных из 11

- **exp_id:** EX-20261209-06
- **skill:** все 25 скиллов каталога (`docs/skills/catalog.json`)
- **var:** `tools` (способ разрешения путей при проверке)
- **date:** 2026-12-09 · **by:** ses_spe11s2026no7Chair01 (Spellmaster)

## Гипотеза (записана ДО прогона)

Если проверять живость ссылок из одного корня (репозиторий dotfiles), то у
скиллов из разных слоёв часть ссылок «не найдётся» — потому что база у каждого
слоя своя. Ожидаю ложные срабатывания; вопрос — сколько и все ли они ложные.

## Прогоны

**Trial** — наивная проверка (все пути от `/home/rudra/dotfiles`):

```
скиллов с битыми ссылками: 11
  [global] tg: 2                    (01-Reference/tg/, .../bridge.md)
  [dotfiles] goal: 1                (goals/<sid>.json — плейсхолдер)
  [dotfiles] parallel-coordination: 2   (plugins/bugfix-capture.ts, session-flush.ts)
  [dotfiles] parallel-sessions: 1       (plugins/tree-hygiene.ts)
  [dotfiles] spec-driven-dev: 1         (plugins/spec-write-routing.ts)
  [dotfiles] tree-hygiene: 4            (plugins/*.ts)
  [vault] capture: 1                    (provider-cards/<id>.md — плейсхолдер)
  [ssa] bootstrap-assess, cross-status, module-registry, portfolio-registry: 6
```

**Baseline** — проверка с учётом слоя:

| слой | база | результат |
|---|---|---|
| global | `opencode-global/.config/opencode/plugins/` | 6/6 плагинов **на месте** |
| vault | репозиторий волта, `origin/main` | `01-Reference/tg/bridge.md` **есть** |
| vault | `01-Reference/provider-cards/` | каталог **есть** (плейсхолдер `<id>`) |
| ssa | `~/Projects/SSA/control/docs/` | `module-registry.md`, `portfolio-registry.md` **есть** |
| dotfiles | `goals/<sid>.json` | **плейсхолдер**, не путь |

## Результат: `degraded`

**Реальных битых ссылок — 0.** Все 11 находок наивной проверки ложные, каждая
по одной из трёх причин:

1. **чужой слой** (плагины — global, доки SSA — в `SSA/control/`);
2. **другой репозиторий** (`01-Reference/tg/` — волт, и то в `origin/main`,
   а не в рабочей ветке);
3. **плейсхолдер** (`<sid>`, `<id>` — шаблон, а не путь).

## Что именно ломается

| что | при проверке без слоя |
|---|---|
| **шаг** | шаг «проверить ссылку» формально выполняется, вердикт — ложный |
| **состояние** | скилл объявляется «битым», хотя исполним |
| **запись** | ложный FAIL попадает в отчёт проверки — с видом факта |
| **следствие** | агент начинает «чинить» рабочий скилл; доверие к проверке падает |

## Связь с инцидентом приёмки (важно)

Ровно этот механизм дал **ложные блокеры вердиктора** по скиллу `tg` (09.12):
проверяющий искал `01-Reference/tg/` в `origin/main` **dotfiles** вместо волта.
Опыт показывает: причина не в невнимательности, а в отсутствии правила
«сначала определи слой/репозиторий — потом разрешай путь».

Правило для лаборатории: любая проверка ссылок обязана объявлять базу
разрешения; без этого её FAIL не принимается.

## Как перепроверить

```bash
# global-слой
ls ~/dotfiles/opencode-global/.config/opencode/plugins/{bugfix-capture,session-flush,tree-hygiene,spec-write-routing,branch-auto,main-protector}.ts
# волт
git -C ~/Projects/OpenCode-Vault cat-file -e origin/main:01-Reference/tg/bridge.md && echo OK
# ssa
ls ~/Projects/SSA/control/docs/{module-registry,portfolio-registry}.md
```
