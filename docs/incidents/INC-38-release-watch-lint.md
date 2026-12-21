# INC-38: release-watch потерял уведомление о релизе 2.6.6 на lint-гейте письма

- **Дата:** 2026-12-21
- **Статус:** исправлено
- **Область:** tools/opencode-release-watch / ship-mail

## Symptom

`release-watch.service` failed (21.12 15:48, rc=2): «release-watch: письмо не
доставлено: ship-mail: lint не пройден — письмо не отправлено». Уведомление о
вышедшем OpenCode 2.6.6 в ящик Мастерской не попало (владелец узнал о релизе
из другого источника).

## Repro

```bash
journalctl --user -u release-watch.service -n 4 --no-pager
cat /tmp/opencode/release-watch-letter.md      # сохранённое письмо: без frontmatter
python3 ~/dotfiles/tools/ship-mail/lint_letter.py --file /tmp/opencode/release-watch-letter.md ...
# FAIL: нет заголовков type/from/to/title/ref, нет разделов СДЕЛАНО/ЗАБЛОКИРОВАНО/ЖДЁТ
```

## Root cause

`send_letter()` собирал письмо в свободном markdown-формате (без frontmatter
Р-090 и без трёх обязательных разделов); lint-гейт ship-mail отклоняет такие
письма. Сторож ставился до ужесточения lint-гейта — регресс не в стороже, а в
несоответствии протоколу писем. Состояние (`last_reported=2.2.5`) не
обновлялось при неудаче — повторные прогоны молча повторяли отказ.

## Fix

`release-watch.py`: новое `build_letter(tag, body, installed)` — письмо с
frontmatter (type/from/to/title/ref/ts), разделами СДЕЛАНО / ЗАБЛОКИРОВАНО /
ЖДЁТ (Слой 1 — как есть; Слой 2/3 — в ЖДЁТ) и фразой
«после выполнения разбора слоёв продолжаю сторож релизов.»; `send_letter`
использует его. `py_compile` OK; lint-тест письма 2.6.6 → rc=0 (только WARN).

## Evidence

- `journalctl --user -u release-watch.service` — 21.12 15:48:34 rc=2, lint FAIL
- `/tmp/opencode/release-watch-letter.md` — старый формат без frontmatter
- `state.json`: `last_reported=2.2.5` (2.6.6 не отчитан)
- новый генератор: lint rc=0 (WARN «/api/plugin/gui не найден на диске» — допустим)
- доставка пропущенного письма 2.6.6 новым форматом + `last_reported=2.6.6` (см. ход)
