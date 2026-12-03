#!/usr/bin/env python3
"""03.12: техническая блокировка hr СНЯТА (слово владельца, ограничение
номинальное). Место прежних тестов read_only — проверка, что флага нет и
отправка не блокируется. Полный набор — test_tg_broker_hr_open.py."""
import importlib.util
import os
import sys

BIN = os.path.expanduser("~/dotfiles/scripts/.local/bin")
sys.path.insert(0, BIN)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hr_read_only_flag_removed():
    tp = _load("tg_profile_no_ro", os.path.join(BIN, "tg_profile.py"))
    assert "read_only" not in tp.PROFILES["hr"]


def test_broker_has_no_read_only_checks():
    src = open(os.path.join(BIN, "tg-broker.py"), encoding="utf-8").read()
    assert "_assert_not_read_only" not in src
    assert "_allow_reply_inbound" not in src
