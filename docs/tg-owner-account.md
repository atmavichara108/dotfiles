# Второй TG-аккаунт владельца в общем брокере (Р-140, операция по мандату ЦУ 25.12)

Слово владельца (basis: quoted, 25.12): «вхожу с @Atma_Vichara108 - сначала уведоми ЦУ
потому что это касается брокера, это нужно сделать один раз в одном месте чтобы можно
было пользоваться любыми инструментами в любых проектах использующих тг».

## Что сделано (dotfiles)

| Компонент | Где |
|---|---|
| Профиль `owner` (алиас `b2bowner`) | `scripts/.local/bin/tg_profile.py` |
| Сессия / замок | `~/.local/state/tg-auth/owner.session(.lock)` — отдельные |
| Сокет | `~/.local/state/tg-auth/owner-broker.sock` |
| Юнит | `systemd/.config/systemd/user/tg-owner-broker.service` (включать после входа) |
| Логин владельца | `scripts/.local/bin/tg-owner-login.py` (перенесён из HR; account.session не трогается) |
| Клиент | `tg_broker_client.sock_path()` читает `TG_BROKER_SOCKET` — любой проект выбирает экземпляр брокера env'ом |
| Whitelist | `~/.config/b2b-tg/targets.json` — пишет sync Отдела HR (`b2b_tg_sync.py`), только диалоги, сопоставленные с лидами B2B |
| Документация | этот файл |

## Политика профиля `owner`

- **read-only**: `send`/`send_file`/`send_dm`/`topic_*`/`join`/`leave` — отказ в брокере
  (guard в dispatch, Р-140); read НЕ помечает прочитанным (Telethon iter_messages).
- targeted: цель обязательна и только из `~/.config/b2b-tg/targets.json` (или observed
  окно чтения 7 суток, как у hr) — отказ до сети при отсутствии.
- Канон 02.12 соблюдён: owner.session — отдельный файл+замок, `account.session` не
  трогается, копий сессии нет.

## Порядок запуска

1. Владелец: `python3 ~/.local/bin/tg-owner-login.py` (телефон/код/2FA) — один раз.
2. `systemctl --user enable --now tg-owner-broker.service`
3. Смоук: `TG_BROKER_SOCKET=~/.local/state/tg-auth/owner-broker.sock python3 ~/.local/bin/tg_broker_client.py ping` (или `bc.call("ping")`/`whoami`).
4. Проектный синк Отдела HR переводится на общий клиент (`TG_BROKER_SOCKET` env), их
   временные `tg_owner_broker.py`/`tg_owner_login.py` убираются HR после переноса.

## Использование из любого проекта

```python
import os
os.environ.setdefault("TG_BROKER_SOCKET",
                      os.path.expanduser("~/.local/state/tg-auth/owner-broker.sock"))
import tg_broker_client as bc
r = bc.call("read", profile="owner", target="-100…|@username", limit=300)
```
Профиль также отвечает на `b2bowner` (алиас).