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
COPY="${BENCH_COPY:-/tmp/opencode/bench-origin}"

sync_copy() {
  mkdir -p "$COPY"
  # origin/main — единственный источник: локальная ветка main отстаёт
  # (клонирование «main» даёт старый код; проверено 11.12).
  git -C "$REPO" archive origin/main | tar -x -C "$COPY"
  echo "копия из origin/main: $(sha256sum "$COPY/tools/bench/runner.py" | cut -c1-12)"
}

if [[ "${1:-}" == "sync" ]]; then
  sync_copy
  exit 0
fi

sync_copy
cd "$COPY"
python3 tools/bench/runner.py "$@"
