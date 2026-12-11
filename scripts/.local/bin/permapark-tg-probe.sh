#!/usr/bin/env bash
# permapark-tg-probe — проверка живости зова сторожа без побудки сессии.
#
# Запускается таймером (permapark-tg-probe.timer, каждые 15 мин).
# Успех — тишина: строка dry уже пишется в журнал сторожа.
# Сбой (rc≠0) — письмо ЦУ с причиной из dry.err и НИЧЕГО больше.
#
# «from» — сессия ИЦ: она зарегистрирована в peer-registry и является владельцем
# этого инструмента (решение по заявке ЦУ 11.12: адресат — ЦУ, отправитель — ИЦ).
set -uo pipefail

GUARD="$HOME/dotfiles/scripts/.local/bin/permapark-tg-guard.py"
MAIL="$HOME/dotfiles/tools/ship-mail/ship-mail.sh"
FROM_SID="${PROBE_FROM_SID:-ses_ece7b76c8ffeOkYZqZe38QbTVx}"
TO_SID="${PROBE_TO_SID:-ses_eceb23a71ffeJO9QnFou8VngZC}"
LOGDIR="$HOME/.local/state/permapark-tg"
LOG="$LOGDIR/probe.log"
mkdir -p "$LOGDIR" 2>/dev/null || true

extra=()
if [[ -n "${PROBE_BAD_TITLE:-}" ]]; then
  # тест-хук: искусственный сбой (неверный адрес зова) для приёмки оповещения
  extra=(--wake-title "$PROBE_BAD_TITLE")
fi
out="$(/usr/bin/python3 "$GUARD" --probe-wake "таймер: проверка зова" "${extra[@]}" 2>&1)"
rc=$?
printf '%s rc=%s %s\n' "$(date -u +%FT%TZ)" "$rc" "$out" >> "$LOG"

if [[ $rc -eq 0 ]]; then
  exit 0
fi

reason="$(printf '%s' "$out" | /usr/bin/python3 -c '
import json,sys
try:
    d=json.loads(sys.stdin.read().strip().splitlines()[-1])
    dry=d.get("dry") or {}
    print(dry.get("err") or "причина не указана")
except Exception:
    print("не удалось разобрать вывод пробы")
')"

letter="$(mktemp)"
cat > "$letter" <<EOF
## СДЕЛАНО

**Проверка зова сторожа не прошла (rc≠0). Автопроверка таймером, каждые 15 минут.**

\`\`\`text
$(printf '%s' "$out" | tail -c 600)
\`\`\`

## ЗАБЛОКИРОВАНО

- Зов может не доходить до рабочей группы PermaPark: причина — $reason

## ЖДЁТ

- Проверки: жив ли эндпоинт, найден ли токен, существует ли сессия «Рабочая группа PermaPark».

После выполнения — продолжаю свою работу.
EOF

bash "$MAIL" send --to "$TO_SID" --from "$FROM_SID" \
  --title "Сторож PermaPark: проба зова не прошла — $reason" \
  --ref "permapark-probe-alarm" --file "$letter" >/dev/null 2>&1
rm -f "$letter"
exit 0
