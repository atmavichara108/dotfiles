---
type: Incident
id: INC-20
title: "sudo отвергает верный пароль: pam_faillock блокирует аккаунт после безтерминальных вызовов"
status: fixed
date: 2026-12-08
---

# INC-20 — «sudo пишет, что пароль неверный, хотя он верный»

## Symptom

Владелец вводит верный пароль, sudo отвечает «Sorry, try again» и после трёх
попыток — «3 incorrect password attempts». Пароль при этом не менялся и не истёк.

Слово владельца (basis: quoted, 2026-12-08): «у меня в терминале какая то проблема
с судо, пишет неправильно ввожу пароль, но я ввожу правильный пароль. почини и
узнай причину».

## Repro (по журналу, 2026-12-08)

```
16:40:16 sudo[1460993]: pam_unix(sudo:auth): conversation failed
16:40:16 sudo[1460993]: pam_unix(sudo:auth): auth could not identify password for [rudra]
16:40:18 sudo[1461175]: ... (то же)
16:40:21 sudo[1461287]: ... (то же)
16:40:21 sudo[1461287]: pam_faillock(sudo:auth): Consecutive login failures for user rudra account temporarily locked
16:48:14 sudo[1496502]: pam_faillock(sudo:auth): User rudra is temporarily locked out due to 3 consecutive failed login attempts
16:48:42 sudo[1496502]: rudra : 2 incorrect password attempts ; TTY=pts/35 ; PWD=/home/rudra/Projects/dv-hub
```

`faillock --user rudra` показывал три записи `SVC sudo` (16:40:16/18/21).

## Root cause

1. **Три вызова sudo без терминала.** Сообщение `conversation failed` +
   `auth could not identify password` означает, что sudo не смог даже спросить
   пароль (stdin не терминал, askpass нет). Источник — неинтерактивный вызов
   (автоматика/подпроцесс); в истории shell его нет, в журнале нет COMMAND —
   sudo не печатает его при неудачной аутентификации.
2. **pam_faillock считает такой отказ «неверным паролем»** (в `/etc/pam.d/system-auth`
   стоят `pam_faillock.so preauth/authfail/authsucc`, порог по умолчанию — 3).
3. **На третьем отказе аккаунт блокируется**, и дальше фаза `preauth` не пускает
   до проверки пароля: верный пароль отвергается с текстом «неверный».
   Отсюда иллюзия «пароль не тот».

Пароль был в порядке: `passwd -S rudra` → `rudra P 2026-01-15 …` (usable,
не истёк, не деактивируется).

## Fix

1. Блокировка снята: `faillock --user rudra --reset` (файл
   `/var/run/faillock/rudra` принадлежит пользователю, root не нужен). После:
   `faillock --user rudra` пуст.
2. Помощник для повторения: `bash ~/dotfiles/tools/sudo/sudo-unlock.sh [user]` —
   показывает состояние до/после и подсказывает проверку `sudo -k; sudo -v`.

## Prevention (что осталось за владельцем / инфраструктурой)

- **Не вызывать sudo без терминала.** Скрипты и агенты не должны запускать
  `sudo` там, где нет tty; при неудаче это не «ошибка», а заряд в faillock.
- **Ослабить порог (нужен root, зона владельца):**
  `sudo tee /etc/security/faillock.conf <<'EOF'`
  `deny = 5`
  `unlock_time = 60`
  `EOF`
  Это не лечит причину, но не запирает аккаунт на 10 минут из-за трёх чужих
  безтерминальных попыток.
- **Диагностика при повторе:** `faillock --user $USER` и
  `journalctl -b | grep -E "faillock|conversation failed"` — строка
  `conversation failed` сразу указывает, что виноват не пароль, а запуск без tty.

## Evidence

- `faillock --user rudra` до правки: 3 записи `SVC sudo`, после: пусто.
- `passwd -S rudra`: `P` (пароль пригоден), `chage -l`: не истёк.
- Журнал: три `conversation failed` подряд (16:40:16/18/21) → `account temporarily locked` (16:40:21).

## Status

fixed (блокировка снята, причина установлена; порог faillock — предложение владельцу)
