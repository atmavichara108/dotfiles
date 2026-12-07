#!/usr/bin/env python3
"""Счётчик отправок — по профилю (ЦУ 07.12): нецелевая линия не меняет
hr-счётчик; hr меняет только свой; успешные hr = строки журнала (ok)."""
import asyncio
import importlib.util
import json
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


def _mk(monkeypatch, tmp_path):
    profiles = {
        "hr": {"name": "hr", "env_file": "/nonexistent", "group_key": None,
               "group_default": None, "targeted": True, "chat_scope": True,
               "state_dir": str(tmp_path / "hr-tg")},
        "portal": {"name": "portal", "env_file": "/nonexistent",
                   "group_key": "PORTAL_GROUP_ID", "group_default": "-1002",
                   "chat_scope": True, "state_dir": str(tmp_path / "portal-tg")},
    }
    fake = types.SimpleNamespace(
        PROFILES=profiles,
        AUTH_SESSION="~/.local/state/tg-auth/account.session",
        AUTH_LOCK="~/.local/state/tg-auth/broker.lock",
        BROKER_SOCKET="~/.local/state/tg-auth/broker.sock",
        load_env=lambda p: {}, parse_proxy=lambda s: None,
        profile=lambda name: profiles[name])
    monkeypatch.setitem(sys.modules, "tg_profile", fake)
    mod = _load("tg_broker_scope", os.path.join(BIN, "tg-broker.py"))
    b = mod.Broker.__new__(mod.Broker)
    b.profiles = {n: {"def": p, "env": {}} for n, p in profiles.items()}
    b.entities = {}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None
    return mod, b, profiles


def _counter(path):
    if not os.path.exists(path):
        return {}
    return json.load(open(path, encoding="utf-8"))


def test_non_targeted_send_does_not_touch_hr(monkeypatch, tmp_path):
    mod, b, profs = _mk(monkeypatch, tmp_path)
    b._check_topic = lambda prof, t, for_send=False: None
    b._entity = lambda profile: -1002

    class _C:
        async def send_message(self, ent, text, reply_to=None, **kw):
            return types.SimpleNamespace(id=500)

    b.client = _C()
    hr_path = tmp_path / "hr-tg" / "send-counter.json"
    portal_path = tmp_path / "portal-tg" / "send-counter.json"
    asyncio.run(b.send("portal", "chat", "привет"))
    assert sum(_counter(str(portal_path)).values()) == 1  # свой счётчик
    assert not hr_path.exists()  # hr-счётчик не тронут


def test_hr_send_counter_only_own(monkeypatch, tmp_path):
    mod, b, profs = _mk(monkeypatch, tmp_path)
    b._require_target = lambda prof, t, window: t
    b._resolve_entity = lambda *a: asyncio.sleep(0, result=-100999)
    monkeypatch.setattr(mod, "_reserve_send_slot", lambda: True)
    monkeypatch.setattr(mod, "_release_send_slot", lambda: True)

    class _C:
        async def send_message(self, ent, text, reply_to=None, **kw):
            return types.SimpleNamespace(id=600)

    b.client = _C()
    asyncio.run(b.send("hr", "@a", "раз"))
    rows = [json.loads(l) for l in
            open(tmp_path / "hr-tg" / "sent.jsonl", encoding="utf-8")]
    ok = [r for r in rows if r["result"] == "ok"]
    assert len(ok) == 1
    assert not (tmp_path / "portal-tg" / "send-counter.json").exists()
