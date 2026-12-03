#!/usr/bin/env python3
"""03.12 вечер: техническая блокировка hr СНЯТА по слову владельца
(ограничение номинальное: только первое письмо новому контакту до 10.12,
и та попытка безвредна — Telegram не доставит).

Проверяем: профиль hr без read_only; send/send_file проходят;
reply_inbound работает как полезность (ответ тредом), а не как дверь.
"""
import asyncio
import importlib.util
import os
import sys
import types

import pytest

BIN = os.path.expanduser("~/dotfiles/scripts/.local/bin")
sys.path.insert(0, BIN)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tg_profile = _load("tg_profile_open", os.path.join(BIN, "tg_profile.py"))
tg_broker = _load("tg_broker_open", os.path.join(BIN, "tg-broker.py"))


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    """Живой ~/.local/state/<profile>-tg/ тесты не трогают НИКОГДА."""
    for prof in tg_broker.tg_profile.PROFILES.values():
        monkeypatch.setitem(prof, "state_dir", str(tmp_path / "state"))


def _mk_broker():
    b = tg_broker.Broker.__new__(tg_broker.Broker)
    b.profiles = {n: {"def": p, "env": {}}
                  for n, p in tg_broker.tg_profile.PROFILES.items()}
    b.entities = {}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None
    b._require_target = lambda prof, t, window: t

    async def _resolve(profile, target):
        return -100999

    b._resolve_entity = _resolve

    class _Client:
        def __init__(self):
            self.sent = []

        async def send_message(self, ent, text, reply_to=None, **kw):
            self.sent.append({"text": text, "reply_to": reply_to})
            return types.SimpleNamespace(id=999)

        async def send_file(self, ent, path, caption=None, **kw):
            self.sent.append({"path": path})
            return types.SimpleNamespace(id=1000)

    b.client = _Client()
    return b


@pytest.fixture(autouse=True)
def _stub_valve(monkeypatch):
    monkeypatch.setattr(tg_broker, "_reserve_send_slot", lambda: True)
    monkeypatch.setattr(tg_broker, "_release_send_slot", lambda: True)


def test_hr_profile_has_no_read_only():
    assert "read_only" not in tg_profile.PROFILES["hr"]


def test_hr_send_allowed():
    b = _mk_broker()
    res = asyncio.run(b.send("hr", "@Burlacou", "Здравствуйте!"))
    assert res["ok"] is True
    assert b.client.sent[0]["text"] == "Здравствуйте!"


def test_hr_send_to_new_contact_attempt_passes():
    # попытка безвредна: наша сторона не отказывает
    b = _mk_broker()
    res = asyncio.run(b.send("hr", "@new_person", "Первое письмо"))
    assert res["ok"] is True


def test_reply_inbound_is_reply_thread():
    b = _mk_broker()
    res = asyncio.run(b.send("hr", "@Burlacou", "Ответ",
                             reply_inbound=11263))
    assert res["ok"] is True
    assert b.client.sent[0]["reply_to"] == 11263


def test_hr_send_file_allowed(tmp_path):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    b = _mk_broker()
    res = asyncio.run(b.send_file("hr", "@Burlacou", str(f)))
    assert res["ok"] is True
