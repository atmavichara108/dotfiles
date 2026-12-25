#!/usr/bin/env python3
"""Тесты второго аккаунта владельца в tg-broker (Р-140): alias b2bowner,
socket env, read-only guard, unit-файл. Без сети и сессий."""
import importlib.util
import json
import os
import sys

BIN = os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                   "scripts", ".local", "bin"))
sys.path.insert(0, BIN)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_owner_profile_and_alias():
    import tg_profile as tp
    assert "owner" in tp.PROFILES
    assert tp.PROFILES["owner"]["read_only"] is True
    assert tp.PROFILES["owner"]["targets_file"].endswith("b2b-tg/targets.json")
    assert tp.PROFILES["b2bowner"] is tp.PROFILES["owner"]
    assert tp.ALIASES == {"b2bowner": "owner"}


def test_client_socket_env(monkeypatch):
    import tg_broker_client as bc
    monkeypatch.setenv("TG_BROKER_SOCKET", "/tmp/opencode/owner-broker-test.sock")
    import importlib
    importlib.reload(bc)
    assert bc.sock_path().endswith("owner-broker-test.sock")


def _load(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_broker_read_only_guard():
    import tg_profile as tp
    tb = _load("tg_broker_owner_test", os.path.join(BIN, "tg-broker.py"))
    b = tb.Broker.__new__(tb.Broker)
    b.profiles = {n: {"def": p, "env": {}} for n, p in tp.PROFILES.items()}
    b.primary = "ssa"
    b.entities = {}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None

    class W:
        def __init__(self):
            self.buf = bytearray()

        def write(self, data):
            self.buf.extend(data)

        async def drain(self):
            pass

        def close(self):
            pass

    class R:
        async def readline(self):
            return (json.dumps({"op": "send", "profile": "owner",
                                "target": "123", "text": "x"}) + "\n").encode()

    import asyncio

    async def go():
        buf = bytearray()

        class W2:
            def write(self, data):
                buf.extend(data)

            async def drain(self):
                pass

            def close(self):
                pass

        class R2:
            async def readline(self):
                return (json.dumps({"op": "send", "profile": "owner",
                                    "target": "123", "text": "x"}) + "\n").encode()

        await b.handle(R2(), W2())
        return bytes(buf)

    res = json.loads(asyncio.run(go()))
    assert res["ok"] is False
    assert "read_only" in res["error"]


def test_owner_unit_file():
    p = os.path.expanduser("~/dotfiles/systemd/.config/systemd/user/tg-owner-broker.service")
    txt = open(p, encoding="utf-8").read()
    assert "TG_BROKER_PROFILE=owner" in txt
    assert "TG_BROKER_PROFILES=owner" in txt
    assert "owner-broker.sock" in txt
    assert "ExecStart=/usr/bin/python3" in txt