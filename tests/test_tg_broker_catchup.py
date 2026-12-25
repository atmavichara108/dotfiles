#!/usr/bin/env python3
"""Unit-тесты догона событий tg-broker (спека docs/specs/tg-broker-catchup.md).

Моки, без Telegram и сети: backlog watch(min_id), порядок backlog→live,
дедупликация live-дублей, hr-отказ, state-файл шима, health-детект.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types

import pytest
from unittest import mock

BIN = os.path.expanduser("~/dotfiles/scripts/.local/bin")
sys.path.insert(0, BIN)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# tg-broker.py импортирует tg_profile: подменяем минимальным модулем ДО загрузки
_PROFILES = {
    "ssa": {"name": "ssa", "env_file": "/nonexistent", "group_key": "TG_GROUP",
            "group_default": "-1001", "chat_scope": False},
    "portal": {"name": "portal", "env_file": "/nonexistent",
               "group_key": "TG_GROUP", "group_default": "-1002",
               "chat_scope": True},
    "hr": {"name": "hr", "env_file": "/nonexistent", "group_key": "TG_GROUP",
           "group_default": "", "targeted": True},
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
    return _load("tg_broker_under_test", os.path.join(BIN, "tg-broker.py"))


class _SilentReader:
    """Фейковый peer для watch (подпись с reader после фикса fd-leak 18.12):
    read() висит до отмены — EOF не наступает, live-цикл работает."""

    async def read(self, n):
        await asyncio.sleep(3600)


def _mk_broker(mod):
    b = mod.Broker.__new__(mod.Broker)
    b.profiles = {n: {"def": p, "env": {}} for n, p in _PROFILES.items()}
    b.entities = {"ssa": -1001, "portal": -1002}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None
    return b


class _Writer:
    def __init__(self):
        self.items = []

    def write(self, data):
        self.items.append(json.loads(data.decode()))

    async def drain(self):
        # после backlog и первого live — остановить watch
        if len(self.items) >= self.stop_after:
            raise asyncio.CancelledError


def _msg(mid, text="t"):
    return {"id": mid, "topic": 33, "date": "2026-12-03", "from": "u",
            "text": text, "out": False,
            "row": {"id": mid, "text": text}}


def test_watch_backlog_then_live_and_dedup(broker_mod):
    b = _mk_broker(broker_mod)

    async def fake_read(profile, target, limit=20, min_id=0):
        assert min_id == 100
        return {"ok": True, "messages": [_msg(101), _msg(102)]}

    b.read = fake_read
    w = _Writer()
    w.stop_after = 3  # 2 backlog + 1 live (дубль 102 должен быть отброшен)

    async def scenario():
        # live-событие придёт в очередь: дубль 102 и новое 103
        async def feed():
            await asyncio.sleep(0.05)
            for sub_profile, q in list(b.subscribers):
                q.put_nowait({"event": "message", "profile": "ssa",
                              "out": False, "row": {"id": 102}})
                q.put_nowait({"event": "message", "profile": "ssa",
                              "out": False, "row": {"id": 103}})
        task = asyncio.create_task(feed())
        with pytest.raises(asyncio.CancelledError):
            await b.watch(_SilentReader(), w, "ssa", 33, min_id=100)
        task.cancel()

    asyncio.run(scenario())
    ids = [(i.get("row") or {}).get("id") for i in w.items]
    assert ids == [101, 102, 103], ids
    assert w.items[0].get("catchup") is True
    assert w.items[1].get("catchup") is True
    assert "catchup" not in w.items[2]


def test_watch_without_min_id_keeps_old_behaviour(broker_mod):
    b = _mk_broker(broker_mod)

    async def fail_read(*a, **k):
        raise AssertionError("read не должен вызываться без min_id")

    b.read = fail_read
    w = _Writer()
    w.stop_after = 1

    async def scenario():
        async def feed():
            await asyncio.sleep(0.05)
            for _, q in list(b.subscribers):
                q.put_nowait({"event": "message", "profile": "ssa",
                              "out": False, "row": {"id": 500}})
        task = asyncio.create_task(feed())
        with pytest.raises(asyncio.CancelledError):
            await b.watch(_SilentReader(), w, "ssa", 33)  # min_id не передан
        task.cancel()

    asyncio.run(scenario())
    assert len(w.items) == 1
    assert (w.items[0].get("row") or {}).get("id") == 500


def test_watch_hr_still_rejected(broker_mod):
    b = _mk_broker(broker_mod)
    w = _Writer()
    w.stop_after = 99
    asyncio.run(b.watch(_SilentReader(), w, "hr", "chat", min_id=5))
    assert w.items[0]["ok"] is False
    assert "watch не поддерживается" in w.items[0]["error"]


def test_health_detects_gap_and_catches_up(broker_mod):
    b = _mk_broker(broker_mod)
    b.subscribers.append(("ssa", asyncio.Queue()))
    b.last_delivered["ssa"] = 100

    tails = iter([
        [types.SimpleNamespace(id=105, out=False)],       # newest=105 > 100
        [types.SimpleNamespace(id=i, out=False) for i in (101, 102, 103, 104, 105)],
    ])

    async def fake_tail(name, min_id=0, limit=1):
        return next(tails)

    b._chat_tail = fake_tail
    broker_mod._row = lambda m, prof: {"id": m.id}

    real_sleep = asyncio.sleep
    calls = {"n": 0}

    async def one_pass(_):
        # первый sleep пропускаем (тело цикла выполняется один раз),
        # второй — останавливает цикл
        calls["n"] += 1
        if calls["n"] > 1:
            raise asyncio.CancelledError

    async def scenario():
        with pytest.raises(asyncio.CancelledError):
            with mock.patch.object(broker_mod.asyncio, "sleep", one_pass):
                await b._health_loop()

    asyncio.run(scenario())
    q = b.subscribers[0][1]
    got = []
    while not q.empty():
        got.append(q.get_nowait())
    ids = [g["row"]["id"] for g in got]
    assert ids == [101, 102, 103, 104, 105], ids
    assert all(g.get("catchup") is True for g in got)
    assert b.last_delivered["ssa"] == 105


def test_shim_init_last_id_reads_chat_max(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    shim = _load("tg_broker_shim_test2", os.path.join(BIN, "tg_broker_shim.py"))

    class _BC:
        def __init__(self):
            self.calls = []

        def call(self, op, **kw):
            self.calls.append((op, kw))
            return {"ok": True, "messages": [
                {"id": 240}, {"id": 249}]}

    bc = _BC()
    # нет state → читает максимум чата
    assert shim._init_last_id(bc, "serp", 186, 0) == 249
    assert bc.calls[0][0] == "read"
    assert bc.calls[0][1]["limit"] == 1
    # позиция уже есть → сети нет вовсе
    assert shim._init_last_id(bc, "serp", 186, 249) == 249
    assert len(bc.calls) == 1

    class _Dead:
        def call(self, op, **kw):
            raise RuntimeError("broker down")

    assert shim._init_last_id(_Dead(), "serp", 186, 0) == 0


def test_shim_target_for_topic_profiles():
    shim = _load("tg_broker_shim_test3", os.path.join(BIN, "tg_broker_shim.py"))

    def mk(profile):
        obj = shim.BrokerClient.__new__(shim.BrokerClient)
        obj._profile = profile
        return obj

    # топиковые профили: единственный разрешённый топик (не None → не "chat")
    assert mk("serp")._target_for() == 186
    assert mk("dv")._target_for() == 1399
    assert mk("ssa")._target_for() == 33   # read_topics=None → allowed_topics
    # chat_scope: весь чат
    assert mk("portal")._target_for() == "chat"
    assert mk("trademind")._target_for() == "chat"


def test_shim_state_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    shim = _load("tg_broker_shim_test", os.path.join(BIN, "tg_broker_shim.py"))
    assert shim._load_last_id("ssa") == 0
    shim._save_last_id("ssa", 261)
    assert shim._load_last_id("ssa") == 261
    path = shim._watch_state_path("ssa")
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    shim._save_last_id("ssa", 283)  # перезапись атомарна
    assert shim._load_last_id("ssa") == 283
    assert not os.path.exists(path + ".tmp")
