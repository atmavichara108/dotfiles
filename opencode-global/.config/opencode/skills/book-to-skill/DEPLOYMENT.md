# Развёртывание book-to-skill на Корабле (Spellmaster, 19.12)

Вендорен официальный upstream `virgiliojr94/book-to-skill` @ `9baabdea8d47`
(см. `UPSTREAM.sha`; SECURITY-NOTICE — остерегаться подделки
`Leutenegger/book-to-skill`). Правки вендоренного кода не вносятся; апгрейд =
новая ревизия upstream + заявка ИЦ.

## Venv с зависимостями форматов

Live-venv лежит **вне репозитория**: `~/.local/share/book-to-skill/venv`.
Создать/обновить из lockfile:

```bash
uv venv ~/.local/share/book-to-skill/venv
uv pip install --python ~/.local/share/book-to-skill/venv/bin/python \
  -r ~/dotfiles/opencode-global/.config/opencode/skills/book-to-skill/requirements.txt
```

Сеть: через прокси `HTTPS_PROXY=http://127.0.0.1:10809` (канон А, 31.10).

## Запуск экстрактора

```bash
~/.local/share/book-to-skill/venv/bin/python \
  ~/dotfiles/opencode-global/.config/opencode/skills/book-to-skill/scripts/extract.py \
  <путь-к-книге-или-папке>
```

Экстрактор пишет `full_text.txt` + `metadata.json` (с sha256 источников) в
`/tmp/book_skill_work-*` — дальше агент по SKILL.md строит скилл (глава-файлы,
glossary, patterns, cheatsheet) в каталог скиллов.

## Политика deployments

- Файловый режим (Mode 1) — основной: книги/доки, на которые у владельца есть права.
- **Search & Read (MCP libgen) отключён**: сеть + авторские права; не звать.
- Сгенерированные скиллы сторонних книг — приватные, не публиковать и не коммитить
  в репозитории Корабля.
- Прибор-верификатор: `~/dotfiles/tools/skills/book-to-skill-verify.py`.
