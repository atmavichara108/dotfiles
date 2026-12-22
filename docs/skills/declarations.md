# Декларации скиллов: status / owner / assigned

Держатель: Spellmaster (кафедра заклинаний). Формат согласован со Служителем
Обсидиан под пульт скиллов. **Здесь только то, что нельзя вывести из файлов** —
статус, владелец и назначение сверх слоя. Всё остальное (путь, размер, sha,
слой, последний коммит, вызовы) берётся из `catalog.json` и `usage-*.csv`
генератором, а не пишется руками.

Правило источника (§9 протокола): значение поля — **объявление**, а не догадка.
Нет объявления — пишется `не объявлено`, и это честнее выдуманного статуса.

Значения:
- `status`: `рабочий` (файл валиден, виден агентам, проверка проходит) ·
  `черновик` (ещё не готов к применению) · `устаревший` (решение принято явно).
- `owner`: ведомство или линия, которая ведёт скилл.
- `assigned`: список адресатов сверх слоя (кому нужен не всем); пусто — по слою.

## Декларации

```yaml
# общий слой (видят все агенты)
goal-loop:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
crm-canon:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
tsu-comms:
  status: рабочий
  owner: Центральный Узел (ЦУ)
  assigned: []
tsu-coordination:
  status: рабочий
  owner: Центральный Узел (ЦУ)
  assigned: []
tsu-ministry:
  status: рабочий
  owner: Центральный Узел (ЦУ)
  assigned: []
tsu-status:
  status: рабочий
  owner: Центральный Узел (ЦУ)
  assigned: []
tsu-synthesis:
  status: рабочий
  owner: Центральный Узел (ЦУ)
  assigned: []
tg:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster); база — ЦУ
  assigned: []

# слой dotfiles
code-over-doc:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
goal:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
letters-communication:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
parallel-coordination:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
parallel-sessions:
  status: рабочий
  owner: УАС (файл создан ОШ 11.11)
  assigned: []
spec-driven-dev:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []
spec-first:
  status: рабочий
  owner: УАС (файл создан ОШ 11.11)
  assigned: []
tree-hygiene:
  status: рабочий
  owner: dotfiles (sysop)
  assigned: []
waits-registry:
  status: рабочий
  owner: кафедра заклинаний (Spellmaster)
  assigned: []

# слой волт
capability-routing:
  status: рабочий
  owner: волт / ЦУ
  assigned: []
capture:
  status: рабочий
  owner: волт
  assigned: []
decision-queue:
  status: рабочий
  owner: волт
  assigned: []
spec-write-routing:
  status: рабочий
  owner: волт
  assigned: []

# слой SSA
bootstrap-assess:
  status: рабочий
  owner: SSA
  assigned: []
cross-status:
  status: рабочий
  owner: SSA
  assigned: []
module-registry:
  status: рабочий
  owner: SSA
  assigned: []
portfolio-registry:
  status: рабочий
  owner: SSA
  assigned: []

# слой Ekstasis
literary-workflow:
  status: рабочий
  owner: Ekstasis
  assigned: []
```

## Чего здесь нет и почему

- **«0 вызовов»** — это не статус, а факт из `usage-*.csv`. Пульт показывает его
  отдельной колонкой; в `status` его дублировать нельзя, иначе одно число будет
  жить в двух местах и разойдётся.
- **«устаревший»** не выставлен никому: это решение, а не наблюдение. Нужен либо
  факт поломки, либо слово владельца. 6 скиллов без изменений с августа-октября —
  кандидаты на разбор, но не приговор.
- **Язык описаний** — свойство текста, а не статуса; вынесено в заявку отдельно
  (три скилла волта описаны по-английски).
