#!/usr/bin/env python3
"""Unit-тесты технического read-only профиля hr (СРОЧНО, ЦУ 03.12).

send/send_file при read_only → отказ ДО сети (клиент не вызывается);
read/whoami/ping работают; профили без read_only не затронуты.
"""
import asyncio
import importlib.util
import os
import sys
import types

import pytest

BIN = os.path.expanduser("~/dotfiles/scripts/.local/bin")
sys.path.insert(0, BIN)

_PROFILES = {
    "ssa": {"name": "ssa", "env_file": "/nonexistent", "group_key": "TG_GROUP",
            "group_default": "-1001", "chat_scope": False},
    "hr": {"name": "hr", "env_file": "/nonexistent", "group_key": None,
           "group_default": None, "targeted": True, "chat_scope": True,
           "read_only": True},
}


@pytest.fixture()
def broker_mod(monkeypatch):
    fake_profile = types.SimpleNamespace(
        PROFILES=_PROFILES,
        AUTH_SESSION="~/.local/state/tg-auth/account.session",
        AUTH_LOCK="~/.local/state/tg-auth/broker.lock",
        BROKER_SOCKET="~/.local/state/tg-auth/broker.sock",
        load_env=lambda p: {},
        parse_proxy=lambda s: None,
        profile=lambda name: _PROFILES[name],
    )
    monkeypatch.setitem(sys.modules, "tg_profile", fake_profile)
    spec = importlib.util.spec_from_file_location(
        "tg_broker_ro_test", os.path.join(BIN, "tg-broker.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mk_broker(mod):
    b = mod.Broker.__new__(mod.Broker)
    b.profiles = {n: {"def": p, "env": {}} for n, p in _PROFILES.items()}
    b.entities = {}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None

    class _DeadClient:
        def __getattr__(self, name):
            raise AssertionError(
                f"клиент НЕ должен вызываться при read_only (вызов: {name})")

    b.client = _DeadClient()
    return b


def test_send_rejected_before_network(broker_mod):
    b = _mk_broker(broker_mod)
    with pytest.raises(ValueError, match="исходящие отключены"):
        asyncio.run(b.send("hr", "@someone", "тест"))


def test_send_file_rejected_before_network(broker_mod):
    b = _mk_broker(broker_mod)
    with pytest.raises(ValueError, match="исходящие отключены"):
        asyncio.run(b.send_file("hr", "@someone", "/tmp/x.pdf"))


def test_read_still_works_under_read_only(broker_mod):
    b = _mk_broker(broker_mod)
    b._require_target = lambda prof, t, window: t

    async def fake_resolve(profile, target):
        return -100999

    b._resolve_entity = fake_resolve
    b._observe = lambda *a: None

    class _Msgs:
        def __init__(self):
            self.id = 1
            self.text = "входящее"
            self.date = None
            self.out = False
            self.reply_to = None
            self.document = None
            self.photo = None

        async def get_sender(self):
            return None

    class _IterClient:
        def iter_messages(self, ent, limit=20, min_id=0):
            async def gen():
                yield _Msgs()

            return gen()

    b.client = _IterClient()
    res = asyncio.run(b.read("hr", "@someone", limit=1))
    assert res["ok"] is True
    assert res["count"] == 1


def test_other_profiles_not_affected(broker_mod):
    b = _mk_broker(broker_mod)
    # _assert_not_read_only для ssa — не бросает
    broker_mod._assert_not_read_only(b.profiles["ssa"]["def"])
    with pytest.raises(ValueError, match="исходящие отключены"):
        broker_mod._assert_not_read_only(b.profiles["hr"]["def"])
