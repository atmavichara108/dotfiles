#!/usr/bin/env python3
"""Журнал отправок брокера (ЦУ 03.12): одна строка на отправку,
ok/refused, message_id, delivery; счётчик сходится с журналом."""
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
    }
    fake = types.SimpleNamespace(
        PROFILES=profiles,
        AUTH_SESSION="~/.local/state/tg-auth/account.session",
        AUTH_LOCK="~/.local/state/tg-auth/broker.lock",
        BROKER_SOCKET="~/.local/state/tg-auth/broker.sock",
        load_env=lambda p: {}, parse_proxy=lambda s: None,
        profile=lambda name: profiles[name])
    monkeypatch.setitem(sys.modules, "tg_profile", fake)
    mod = _load("tg_broker_ledger", os.path.join(BIN, "tg-broker.py"))
    b = mod.Broker.__new__(mod.Broker)
    b.profiles = {n: {"def": p, "env": {}} for n, p in profiles.items()}
    b.entities = {}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None
    b._require_target = lambda prof, t, window: t
    return mod, b, profiles


def _sent_rows(tmp_path):
    p = tmp_path / "hr-tg" / "sent.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8")]


def test_send_ok_writes_ledger(monkeypatch, tmp_path):
    mod, b, _ = _mk(monkeypatch, tmp_path)
    monkeypatch.setattr(mod, "_reserve_send_slot", lambda: True)
    monkeypatch.setattr(mod, "_release_send_slot", lambda: True)

    async def _resolve(profile, target):
        return -100999

    b._resolve_entity = _resolve

    class _C:
        async def send_message(self, ent, text, reply_to=None, **kw):
            return types.SimpleNamespace(id=11264)

    b.client = _C()
    asyncio.run(b.send("hr", "@Burlacou", "ответ"))
    rows = _sent_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["result"] == "ok"
    assert rows[0]["message_id"] == 11264
    assert rows[0]["delivery"] == "accepted"
    assert rows[0]["op"] == "send"


def test_send_refused_writes_ledger_and_releases(monkeypatch, tmp_path):
    mod, b, _ = _mk(monkeypatch, tmp_path)
    calls = {"reserve": 0, "release": 0}
    monkeypatch.setattr(mod, "_reserve_send_slot",
                        lambda: calls.__setitem__("reserve", calls["reserve"] + 1))
    monkeypatch.setattr(mod, "_release_send_slot",
                        lambda: calls.__setitem__("release", calls["release"] + 1))

    async def _resolve(profile, target):
        return -100999

    b._resolve_entity = _resolve

    class _C:
        async def send_message(self, ent, text, reply_to=None, **kw):
            raise RuntimeError("CHAT_WRITE_FORBIDDEN")

    b.client = _C()
    with pytest.raises(RuntimeError):
        asyncio.run(b.send("hr", "@new_contact", "первое"))
    rows = _sent_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["result"] == "refused"
    assert rows[0]["delivery"] == "failed"
    assert rows[0]["message_id"] is None
    assert calls["reserve"] == 1 and calls["release"] == 1  # слот возвращён


def test_counter_moves_only_on_success(monkeypatch, tmp_path):
    mod, b, _ = _mk(monkeypatch, tmp_path)
    # реальный клапан, но счётчик/состояние — во временном каталоге
    monkeypatch.setattr(mod, "HR_STATE_DIR", str(tmp_path / "hr-tg"))
    monkeypatch.setattr(mod, "SEND_COUNTER_PATH",
                        str(tmp_path / "hr-tg" / "send-counter.json"))

    async def _resolve(profile, target):
        return -100999

    b._resolve_entity = _resolve

    class _Ok:
        async def send_message(self, ent, text, reply_to=None, **kw):
            return types.SimpleNamespace(id=1)

    b.client = _Ok()
    asyncio.run(b.send("hr", "@a", "раз"))  # успех → +1

    def counter():
        return json.load(open(tmp_path / "hr-tg" / "send-counter.json",
                              encoding="utf-8"))

    c1 = counter()
    val = sum(c1.values())
    assert val == 1, c1

    class _Fail:
        async def send_message(self, ent, text, reply_to=None, **kw):
            raise RuntimeError("CHAT_WRITE_FORBIDDEN")

    b.client = _Fail()
    with pytest.raises(RuntimeError):
        asyncio.run(b.send("hr", "@b", "два"))  # отказ → счётчик не вырос
    val2 = sum(counter().values())
    assert val2 == val, f"отказ съел квоту: {val} → {val2}"
