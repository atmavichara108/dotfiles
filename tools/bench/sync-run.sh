#!/usr/bin/env bash
# bench-run — прогон бенча ТОЛЬКО из копии origin/main.
#
# Зачем: инструменты бенча жили нетрекаемыми копиями, и прогоны шли из разных
# версий («в живом дереве runner был 3f2f6273 вместо 893d3f19» — Ротатор 11.12,
# карта глюков п.34 P0). Теперь копия собирается командой заново из origin/main,
# sha пишется в отчёт (runner_sha), и расхождение видно в самом файле.
#
# Использование:
#   tools/bench/sync-run.sh run --model <provider/model> --k 3
#   tools/bench/sync-run.sh matrix --out <файл>
#   tools/bench/sync-run.sh sync        # только обновить копию
set -euo pipefail

REPO="${BENCH_REPO:-$HOME/dotfiles}"
COPY="${BENCH_COPY:-$HOME/.local/share/bench-origin}"

sync_copy() {
  # origin/main доступен? Нет — прогон не начинаем: мерить старым кодом хуже,
  # чем не мерить (Ротатор 11.12).
  if ! git -C "$REPO" rev-parse --verify -q origin/main >/dev/null; then
    echo "sync-run: origin/main недоступен в $REPO — прогон отменён" >&2
    exit 4
  fi
  mkdir -p "$COPY"
  # origin/main — единственный источник: локальная ветка main отстаёт
  # (клонирование «main» даёт старый код; проверено 11.12).
  git -C "$REPO" archive origin/main | tar -x -C "$COPY"
  # tar при перезаписи оставляет старые права: исполняемые скрипты копии
  # проставляем явно (прямой вызов, не только через bash).
  python3 -c "import os,sys,pathlib; f=pathlib.Path(sys.argv[1])/'tools'/'bench'/'sync-run.sh'; f.exists() and os.chmod(f,0o755)" "$COPY"
  local copy_sha live_sha
  copy_sha="$(sha256sum "$COPY/tools/bench/runner.py" | cut -c1-12)"
<<<<<<< origin/main
  live_sha="$(sha256sum "$REPO/tools/bench/runner.py" 2>/dev/null | cut -c1-12)"
  echo "копия из origin/main: $copy_sha"
  # Живой каталог — нетрекаемая копия и расходится всегда (Ротатор 11.12):
  # строка говорит это вслух, чтобы открывший файл в дереве не думал, что им меряют.
  if [ -n "$live_sha" ] && [ "$live_sha" = "$copy_sha" ]; then
=======
  # В дереве файлов бенча может не быть вовсе (оставлена обёртка) — это норма,
  # а не ошибка: «нет файла» и продолжаем.
  live_sha="$(sha256sum "$REPO/tools/bench/runner.py" 2>/dev/null | cut -c1-12 || true)"
  echo "копия из origin/main: $copy_sha"
  # Живой каталог — нетрекаемая копия и расходится всегда (Ротатор 11.12):
  # строка говорит это вслух, чтобы открывший файл в дереве не думал, что им меряют.
  if [ -z "$live_sha" ]; then
    echo "live: инструментов в дереве нет (оставлена обёртка) — прогон из копии"
  elif [ "$live_sha" = "$copy_sha" ]; then
>>>>>>> f0de91873b84ce65d8c43b908fd608fa7bd3704d
    echo "live: совпадает (можно и из дерева, но правило — только копия)"
  else
    echo "live: УСТАРЕЛ ($live_sha ≠ $copy_sha) — прогон идёт из копии, не из дерева"
  fi
}

if [[ "${1:-}" == "sync" ]]; then
  sync_copy
  exit 0
fi

sync_copy
cd "$COPY"
python3 tools/bench/runner.py "$@"
