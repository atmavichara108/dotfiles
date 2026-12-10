#!/usr/bin/env bash
# Самопроверка гейта путей в письмах (lint_letter.py).
#
# Закрывает класс дефектов, найденных 2026-12-10:
#   1. репо-относительный путь (docs/reports/x.md) — отказ, а не тишина;
#   2. имя модели (provider/model-3.5, V4.1-Flash) — НЕ путь, письмо проходит;
#   3. URL (https://, chrome://) — не путь, ложных нет;
#   4. цитата-пример (строка со словом «пример») — не проверяется.
#
# Запуск: tools/ship-mail/selftest-lint-paths.sh  (rc=0 — все фикстуры сошлись)
set -u
cd "$(dirname "$0")/../.." || exit 1
LINT=tools/ship-mail/lint_letter.py
FROM=ses_selftestLintPaths01
TO=ses_selftestTarget0001
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
fail=0

# $1 — имя фикстуры, $2 — ожидание (pass|fail), $3 — обязательный текст в выводе
check() {
  local name="$1" expect="$2" needle="$3" out rc
  out=$(python3 "$LINT" --file "$TMP/$name.md" --from "$FROM" --to "$TO" \
        --ref "selftest-$name-$(date +%s%N)" --title "selftest" 2>&1)
  rc=$?
  if [ "$expect" = pass ]; then
    if [ "$rc" -ne 0 ]; then
      echo "  ✗ $name: ожидался PASS, rc=$rc"; echo "$out" | grep -E "FAIL" | head -3; fail=1
    elif [ -n "$needle" ] && ! printf '%s' "$out" | grep -q "$needle"; then
      echo "  ✗ $name: PASS, но нет «$needle»"; fail=1
    else
      echo "  ✓ $name: PASS"
    fi
  else
    if [ "$rc" -eq 0 ]; then
      echo "  ✗ $name: ожидался FAIL, пришёл PASS"; fail=1
    elif [ -n "$needle" ] && ! printf '%s' "$out" | grep -q "$needle"; then
      echo "  ✗ $name: FAIL, но не назван «$needle»"; echo "$out" | head -3; fail=1
    else
      echo "  ✓ $name: FAIL ($needle)"
    fi
  fi
}

mk() { printf '%s\n' "## СДЕЛАНО" "$2" "" "## ЗАБЛОКИРОВАНО" "Нет." "" \
       "## ЖДЁТ" "Нет. После выполнения задачи продолжу работу." > "$TMP/$1.md"; }

# 1. Относительный путь существующего файла — отказ с подсказкой корня.
mk rel_found "Отчёт: docs/reports/incidents-2026-12-10.md"
check rel_found fail "путь без репо"

# 2. Имена моделей — не пути (дефект, названный ЦУ 2026-12-10).
mk model_names "Пины: amd-radeon/DeepSeek-V4.1-Flash, nvidia/nvidia/nemotron-3.5-550b-a12b и opencode-go/deepseek-v4.1-flash."
check model_names pass "LINT PASS"

# 3. Версия в имени файла-модели с точкой и цифрой — тоже не путь.
mk model_dotted "Допуск: zai/glm-5.2-mini и amd-radeon/qwen2.5-coder-32b."
check model_dotted pass "LINT PASS"

# 4. Полный путь с корнем — проходит.
mk full_path "Отчёт: ~/dotfiles/docs/reports/incidents-2026-12-10.md"
check full_path pass "LINT PASS"

# 5. URL и chrome:// — не пути.
mk urls "Строки: https://dashboard.twitch.tv/u/max_rudra/stream и chrome://settings/content/microphone"
check urls pass "LINT PASS"

# 6. Цитата-пример не проверяется (иначе о дефекте нельзя написать письмо).
mk quoted "Пример дефекта: docs/reports/x.md — так писать нельзя."
check quoted pass "LINT PASS"

# 7. Путь без корня в известном репо, но файла нет (сокращение) — отказ.
mk rel_missing "Волт: 01-Reference/model-cards/opencode/no-such-card.md"
check rel_missing fail "путь без репо"

# 8. Пустой ref: один отказ «ref пустой», без ссылок на чужие письма
#    (дефект, названный ЦУ 2026-12-10: пустой ref считался отправленным).
mk empty_ref "Просто письмо без ref."
out=$(python3 "$LINT" --file "$TMP/empty_ref.md" --from "$FROM" --to "$TO" --title "selftest" 2>&1)
rc=$?
if [ "$rc" -eq 0 ]; then
  echo "  ✗ empty_ref: ожидался FAIL, пришёл PASS"; fail=1
elif printf '%s' "$out" | grep -q "уже отправлен письмом"; then
  echo "  ✗ empty_ref: пустой ref сверяется с чужими письмами"; fail=1
elif ! printf '%s' "$out" | grep -q "ref пустой"; then
  echo "  ✗ empty_ref: отказ есть, но не назван «ref пустой»"; fail=1
else
  echo "  ✓ empty_ref: FAIL (ref пустой, без ложных ссылок)"
fi

if [ "$fail" -eq 0 ]; then
  echo "SELFTEST PASS: 8 фикстур — гейт путей ведёт себя как заявлено"
  exit 0
fi
echo "SELFTEST FAIL: см. ✗ выше"
exit 1
