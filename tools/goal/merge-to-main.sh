#!/usr/bin/env bash
# merge-to-main — безопасный слив ветки в origin/main.
#
# Зачем: за один час два merge прошли с маркерами конфликта (я не проверил код
# возврата merge-tree перед push). Файл с «<<<<<<<» попадал в общую базу.
# Теперь процедура — скрипт: любое расхождение = СТОП.
#
# Использование:
#   tools/goal/merge-to-main.sh <ветка> "<сообщение merge>"
#
# Проверки, без которых push не делается:
#   1. ветка и origin/main существуют;
#   2. merge-tree не даёт конфликтов (иначе — печать и exit 4);
#   3. в итоговом дереве нет merge-маркеров;
#   4. после push — сверка, что main указывает на созданный коммит.
set -euo pipefail

REPO="${MERGE_REPO:-$HOME/dotfiles}"
BRANCH="${1:?укажи ветку, напр. task/ship-care-20261209}"
MSG="${2:?укажи сообщение merge-коммита}"

git -C "$REPO" fetch -q origin || true
git -C "$REPO" rev-parse --verify -q "origin/$BRANCH" >/dev/null \
  || { echo "merge-to-main: нет origin/$BRANCH" >&2; exit 2; }
git -C "$REPO" rev-parse --verify -q origin/main >/dev/null \
  || { echo "merge-to-main: нет origin/main" >&2; exit 2; }

TREE_INFO="$(git -C "$REPO" merge-tree --write-tree origin/main "origin/$BRANCH" 2>&1 || true)"
TREE="$(printf '%s\n' "$TREE_INFO" | head -1)"
if printf '%s\n' "$TREE_INFO" | grep -q "КОНФЛИКТ"; then
  echo "merge-to-main: КОНФЛИКТЫ — слив отменён:" >&2
  printf '%s\n' "$TREE_INFO" | grep "КОНФЛИКТ" | head -10 >&2
  exit 4
fi

# маркеры в итоговом дереве (страховка поверх merge-tree)
if git -C "$REPO" grep -qE '^(<<<<<<<|>>>>>>>|=======)$' "$TREE" -- . 2>/dev/null; then
  echo "merge-to-main: в дереве есть merge-маркеры — слив отменён" >&2
  exit 5
fi

COMMIT="$(git -C "$REPO" commit-tree "$TREE" \
  -p "$(git -C "$REPO" rev-parse origin/main)" \
  -p "$(git -C "$REPO" rev-parse "origin/$BRANCH")" -m "$MSG")"

git -C "$REPO" push -q origin "${COMMIT}:refs/heads/main"
git -C "$REPO" fetch -q origin || true
if [ "$(git -C "$REPO" rev-parse origin/main)" != "$COMMIT" ]; then
  echo "merge-to-main: main не указывает на созданный коммит — проверь вручную" >&2
  exit 6
fi
echo "merge-to-main: ok $COMMIT"
