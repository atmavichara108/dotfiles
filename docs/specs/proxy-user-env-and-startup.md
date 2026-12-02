# Спека: http-прокси в пользовательском окружении + старт new-api после прокси

Дата: 2026-12-02. Инициатор: УАС (письмо `uas-ic-opencode-serve-proxy-1202`),
решения ИЦ — письмо `uas-ic-proxy-decisions-1202`. Слово владельца: «делай обе»
(02.12.2026, basis: quoted). Исполнитель: ИЦ.

## Проблема

A. `~/.config/environment.d/proxy.conf` генерируется `proxyctl` и содержит только
`ALL_PROXY` (socks). Пользовательские процессы вне `~/.zshrc` (systemd user
services, GUI) не видят http-прокси: Bun/OpenCode socks не читает — уже дало
451 у nvidia в `opencode-serve.service` (чинено точечно там).

B. Гонка старта: 02.12 шлюз `new-api` поднялся 15:15:53, прокси-ядро (Happ) —
15:18:30; в окне ~2.5 мин шлюз отдавал 500 на все алиасы. Happ — не systemd-юнит,
зависимость `After=` невозможна конструктивно.

## Scope

1. `scripts/.local/bin/proxyctl` — генерация http-переменных в happ-режиме.
2. `systemd/.config/systemd/user/new-api.service` — новый файл в пакете
   (миграция живого файла из `~/.config/systemd/user/` в stow), добавление
   `ExecStartPre` с конечным ожиданием порта прокси.

Вне scope: `opencode-serve.service` (уже в main, `d6babb1`), другие юниты,
переключение боевого режима прокси на tor, рестарт боевого new-api
(правка применится при следующем старте юнита).

## Требования и критерии

### A. proxyctl

- A1. happ/auto→happ: `proxy.conf` содержит `ALL_PROXY` (как раньше) +
  `HTTP_PROXY=HTTPS_PROXY=http://127.0.0.1:10809` +
  `NO_PROXY=localhost,127.0.0.1,::1,.local`.
- A2. tor/auto→tor: http-переменных в файле НЕТ (у Tor нет http-порта —
  иначе процессы пойдут в мёртвый прокси); `systemctl --user unset-environment`
  для `HTTP_PROXY HTTPS_PROXY NO_PROXY` (снять следы happ).
- A3. off: `ALL_PROXY=` пуст, http-переменных нет, unset для всех.
- A4. `systemctl --user set-environment` вызывается для новых переменных
  (не только файла), ошибки systemctl не фатальны (как раньше).
- A5. Регресс: поведение `ALL_PROXY`, режимы, `status`, port_open не ломаются;
  `bash -n` чист.

### B. new-api.service

- B1. Файл в пакете `systemd`, живой `~/.config/systemd/user/new-api.service` —
  симлинк на пакет (stow), содержимое = живое + `ExecStartPre` + комментарий.
- B2. `ExecStartPre`: конечное ожидание порта 10809 — 60 попыток × 2с (≤120с),
  успех при первом открытом порте (exit 0), таймаут → exit 1. Без переменных
  `$` в shell-строке (systemd-подстановка не мешает). Существующие
  `Restart=always`/`RestartSec=5` дают повторную попытку — бесконечных
  процессов нет.
- B3. `systemd-analyze verify` — rc=0; `systemctl --user daemon-reload` —
  юнит виден с новой строкой.
- B4. Реальный прогон логики ожидания при живом порте — мгновенный exit 0.
- B5. Прочие строки юнита (ExecStart, Environment, IPAddress*, Restart) —
  без изменений.

## Риски

- Процессы, ранее ходившие напрямую, в happ-режиме пойдут через прокси —
  это и есть цель; `NO_PROXY` защищает localhost и шлюз на 127.0.0.1.
- Тесты tor/off проводятся в изолированном HOME с заглушкой systemctl,
  боевой режим не переключается; вживую применяется только `mode happ`
  (текущий боевой режим).
- Боевой new-api НЕ рестартуется в этом ходе — ExecStartPre вступит при
  следующем старте (загрузка/штатный рестарт).

## Приёмка

Реальные прогоны (A: изолированный тест happ/tor/off + живой `mode happ`;
B: verify + прогон ожидания), затем verifier (прямой пин
`nvidia/poolside/laguna-xs-2.1`, Р-Д-052) и reviewer (`newapi/free-general`),
Р-109. Merge в main — ИЦ (слово владельца «с гитом ты сам решаешь», 02.12).
