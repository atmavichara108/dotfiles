# Спека части B: плагин ротатора v2, регистрация, перепин агентов

Дата: 2026-12-07. `kind: task`. Источник: Ротатор (`rotator-v2-part-b-20261207`),
слово владельца «Да — весь объём» (03.12), уточнение 07.12 (пул-UI, ручной
выбор). Контракт — `docs/specs/rotator-v2-routing-core.md` §6–7 и Приложение А
(волт, коммит `01276341`); здесь — исполнение, не переизобретение.

## Состав (B1–B4)

### B1. Этот файл

Единственная спека исполнения; при расхождении с §6–7 приоритет §6–7.

### B2. Плагин `~/.config/opencode/plugins/rotator-router.ts`

Источники (read-only для плагина):
- `~/Projects/OpenCode-Vault/control-plane/routing/pool.json` — жёсткий фильтр:
  `providers[*].enabled` и `models[*].enabled`; выключенное **не использовать**;
- `.../admission.json` — только `status: admitted`;
- `.../routing.yaml` — класс → кандидаты, порядок (priority = failover).

Хуки (v2; API сверяется по месту, `@opencode-ai/plugin@1.18.5` — v1-типы):
- `prompt`: класс промпта → `switchModel` (провайдер/модель из таблицы);
- `experimental.model.resolve`: `kind=primary` — sticky; `compaction`/`title` —
  дешёвая модель **того же** провайдера (иначе unavailable);
- `retry`: failover на следующего кандидата + `decision={retry:true,delay:0}`;
- `http.response`: 429/5xx → отметка деградации в кэше;
- `ctx.experimental.generate.text`: классификатор (8 с; нет ответа → базовый
  класс роли).

Деградация: таблица/файлы недоступны/биты → агент остаётся на своём пине;
пользователю — ноль ошибок; причина — в журнал.
Журнал: `control-plane/telemetry/switch-journal.jsonl` — единственный писатель
плагин; поля из §6; ключи не пишутся (`redacted:true`).

### B3. Регистрация

`~/.config/opencode/opencode.jsonc`: подключение плагина. Ключи провайдеров не
менять, наружу не выносить.

### B4. Перепин 35 агентов (партиями 6–8, стоп после партии 1)

Порядок (Ц3–Ц5):
1. архив всех 38 файлов слоя → `agent-files-archive-2026-12-07/` (копия,
   не симлинк-обход) — до первой партии;
2. партия 1 (6–8 файлов) → `tools/model-watch/pin-check.py` зелёный, в партии
   ноль `newapi/*` → **стоп, проверка ЦУ**;
3. далее партиями, тот же гейт после каждой; откат партии — `git revert`
   одного коммита.

Пины (из спецификации части A, сверено с `admission.json` = admitted, `pool.json` = enabled):
- code (10): apps-dev, emergency, engine-keeper, foreman, master-enginer,
  mechanic, reverse-craft, senior-dev, system-ops, tree-cop →
  `amd-radeon/DeepSeek-V4.1-Flash` (admitted, pool priority 90; openrouter
  выключен владельцем 07.12 — `cohere/north-mini-code:free` не используем);
- general (24): allismaya, bizmaster, dv-custodian, hubmaster, institute,
  keymaster, master-freela, meta, most-master, obsidian-servant, philosopher,
  professor, rector, researcher, sb, scrum-master, serp-office, shtab, skolar,
  spellmaster, sysop, system-audit, top-manager, ui-ux-dev →
  `nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b` (admitted);
- review (1): reviewer → `amd-radeon/DeepSeek-V4.1-Flash` (провайдер ≠ nvidia,
  Р-109);
- verify (1): verifier — **не трогать** (`nvidia/poolside/laguna-xs-2.1`,
  Р-Д-048/Ц5);
- вне объёма: `build.md`, `plan.md` (нет `model:`).

## Гейты

- G1. `pin-check.py` — зелёный после партии.
- G2. Ноль `newapi/*` в партии (и в итоге — ноль по слою).
- G3. Откат партии одной командой (`git revert <sha>`).
- G4. Живой слой = пакет (симлинк `~/.config/opencode/agent` →
  `~/dotfiles/opencode-global/.config/opencode/agent`); второй копии нет.
- G5. Плагин: при недоступных таблицах агент не меняет модель (деградация).

## Приёмка (Ц1–Ц6 ЦУ + DoD §9)

- Ц1. Приёмка по одному зафиксированному хешу(ам) коммитов dotfiles.
- Ц2. Архив до партии 1; имя с датой.
- Ц3. Порядок: архив → pin-check → партия.
- Ц4. Партия 1 — стоп на проверку ЦУ.
- Ц5. verifier не тронут.
- Ц6. Ноль агентов на `newapi/*` после партии.

## Откат

`git revert` коммита партии + (если надо) отключение плагина в
`opencode.jsonc` → агенты возвращаются на текущие бенч-PASS модели. Пины —
всегда конкретная живая модель, алиасов нет.

## Риски

- v2-хуки не описаны в установленных типах → типы «по месту»; если рантайм не
  даёт хук — сообщить фактом (дефект среды), не обходить молча.
- Перепин 35 файлов одним махом опасен → партии (см. выше).
- Классификатор недоступен → решения по таблице роли, без сбоя.

## Вне scope

Часть A (таблицы/пул/admission/probe/watch) — зона Ротатора; шлюз new-api;
verifier; установка пакетов.
