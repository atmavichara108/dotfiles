#!/usr/bin/env bash
# sudo-unlock — снять блокировку pam_faillock для пользователя.
#
# Зачем: pam_faillock блокирует аккаунт после 3 подряд неудачных попыток.
# «Неудачной» считается и попытка, где sudo вообще не смог спросить пароль
# (запуск без терминала: «conversation failed»). Тогда даже верный пароль
# отвергается с «Sorry, try again» — потому что preauth не пускает до проверки.
#
# Файл /var/run/faillock/<user> принадлежит самому пользователю (0660 user:root),
# поэтому сброс работает без root.
#
# Запуск: bash ~/dotfiles/tools/sudo/sudo-unlock.sh [пользователь]
set -euo pipefail

U="${1:-${USER}}"

echo "faillock до:"
faillock --user "$U" 2>/dev/null | tail -n 8 || true

if faillock --user "$U" --reset 2>/dev/null; then
    echo "блокировка снята: $U"
else
    echo "СБРОС НЕ УДАЛСЯ (нужен root):"
    echo "  sudo faillock --user $U --reset"
    echo "  если и это не идёт — проверить: faillock --user $U; ls -l /var/run/faillock/$U"
    exit 1
fi

echo "faillock после:"
faillock --user "$U" 2>/dev/null | tail -n 4 || true

echo
echo "проверка (спросит пароль один раз): sudo -k; sudo -v && echo ОК"
