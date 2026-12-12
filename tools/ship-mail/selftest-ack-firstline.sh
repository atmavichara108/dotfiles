#!/usr/bin/env bash
# Selftest ack-снипета на фикстурах (УАС 12.12: класс B — фикстура не равна
# реальному объекту; поэтому в наборе есть двойная шапка и секретоподобное).
set -u
here="$(cd "$(dirname "$0")" && pwd)"
fn="$(sed -n '/^first_meaningful_line()/,/^}/p' "$here/ship-mail.sh")"
eval "$fn"
fail=0
check() {
  local file="$1" want="$2" got
  got="$(first_meaningful_line "$here/fixtures/$file")"
  if [ "$got" = "$want" ]; then
    printf 'ok   %s → %s\n' "$file" "$got"
  else
    printf 'FAIL %s → [%s], want [%s]\n' "$file" "$got" "$want"
    fail=1
  fi
}
check ack-normal.md "СДЕЛАНО"
check ack-double-header.md "Тело письма после двух шапок."
check ack-test-label.md "СДЕЛАНО"
check ack-prose-from.md "from: это не шапка, а первая строка текста письма."
check ack-secret.md "—"
exit "$fail"
