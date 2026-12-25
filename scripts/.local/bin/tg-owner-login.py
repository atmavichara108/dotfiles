#!/usr/bin/env python3
"""tg-owner-login — однократный вход владельца во ВТОРОЙ аккаунт
@Atma_Vichara108 (Р-140, слово владельца 25.12). Запускает ВЛАДЕЛЕЦ.

Канон 02.12: один вход на аккаунт; файл сессии owner.session открывает только
свой брокер/логин; account.session не трогается; копий сессии нет.

Спросит телефон (+7…), код из Telegram, пароль 2FA (если включён).
После входа — брокер второго аккаунта:
    systemctl --user enable --now tg-owner-broker.service
"""
import os
import runpy
import sys
from pathlib import Path

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import tg_profile  # noqa: E402

# Профиль owner (алиас b2bowner): сессия owner.session, env — API-ID/HASH приложения.
os.environ["TG_PROFILE"] = "owner"
_PROFILE = tg_profile.profile()
_ENV_FILE, SESSION, _STATE_DIR = tg_profile.paths()
print(f"tg-owner-login: сессия {SESSION} (env: {_ENV_FILE})")
if not os.path.exists(_ENV_FILE):
    print(f"tg-owner-login: нет env-файла {_ENV_FILE} — вход невозможен "
          "(нужны TG_API_ID/TG_API_HASH приложения)", file=sys.stderr)
    sys.exit(2)

runpy.run_path(str(BIN / "tg-login.py"), run_name="__main__")