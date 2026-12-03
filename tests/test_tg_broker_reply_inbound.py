#!/usr/bin/env python3
"""03.12: reply_inbound — полезность (ответ тредом), не дверь.
Полный набор открытой отправки — test_tg_broker_hr_open.py."""
import asyncio
import importlib.util
import os
import sys
import types

BIN = os.path.expanduser("~/dotfiles/scripts/.local/bin")
sys.path.insert(0, BIN)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tg_broker = _load("tg_broker_ri2", os.path.join(BIN, "tg-broker.py"))


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    for prof in tg_broker.tg_profile.PROFILES.values():
        monkeypatch.setitem(prof, "state_dir", str(tmp_path / "state"))


def test_reply_inbound_sets_reply_to(monkeypatch):
    monkeypatch.setattr(tg_broker, "_reserve_send_slot", lambda: True)
    monkeypatch.setattr(tg_broker, "_release_send_slot", lambda: True)
    b = tg_broker.Broker.__new__(tg_broker.Broker)
    b.profiles = {n: {"def": p, "env": {}}
                  for n, p in tg_broker.tg_profile.PROFILES.items()}
    b._require_target = lambda prof, t, window: t
    b._resolve_entity = None

    async def _resolve(profile, target):
        return -100999

    b._resolve_entity = _resolve
    sent = []

    class _C:
        async def send_message(self, ent, text, reply_to=None, **kw):
            sent.append(reply_to)
            return types.SimpleNamespace(id=1)

    b.client = _C()
    res = asyncio.run(b.send("hr", "@Burlacou", "x", reply_inbound=11263))
    assert res["ok"] is True
    assert sent == [11263]
