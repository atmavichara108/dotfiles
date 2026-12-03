#!/usr/bin/env python3
"""Тесты двери reply_inbound при read_only (ЦУ 03.12).

По требованию ЦУ — на РЕАЛЬНОМ tg_profile.py (read_only hr), не на моках
профиля. Мок — только Telegram-клиент.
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


tg_profile = _load("tg_profile_ri", os.path.join(BIN, "tg_profile.py"))
tg_broker = _load("tg_broker_ri", os.path.join(BIN, "tg-broker.py"))


class _Msg:
    def __init__(self, mid, out=False):
        self.id = mid
        self.out = out


def _mk_broker(latest, msgs):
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

        async def get_messages(self, ent, ids=None):
            return msgs.get(int(ids))

        def iter_messages(self, ent, limit=1):
            async def gen():
                yield latest

            return gen()

        async def send_message(self, ent, text, reply_to=None, **kw):
            self.sent.append({"text": text, "reply_to": reply_to})
            return types.SimpleNamespace(id=999)

    b.client = _Client()
    return b


@pytest.fixture(autouse=True)
def _stub_valve(monkeypatch):
    monkeypatch.setattr(tg_broker, "_reserve_send_slot", lambda: True)
    monkeypatch.setattr(tg_broker, "_release_send_slot", lambda: True)


def test_reply_inbound_allowed_when_last_incoming():
    b = _mk_broker(latest=_Msg(11263, out=False),
                   msgs={11263: _Msg(11263, out=False)})
    res = asyncio.run(b.send("hr", "@Burlacou", "Здравствуйте!",
                             reply_inbound=11263))
    assert res["ok"] is True
    assert b.client.sent[0]["reply_to"] == 11263


def test_reply_inbound_second_time_refused():
    # после нашего ответа последнее сообщение — исходящее 11264
    b = _mk_broker(latest=_Msg(11264, out=True),
                   msgs={11263: _Msg(11263, out=False)})
    with pytest.raises(ValueError, match="не последнее входящее"):
        asyncio.run(b.send("hr", "@Burlacou", "Повтор",
                           reply_inbound=11263))
    assert b.client.sent == []


def test_reply_inbound_to_own_message_refused():
    b = _mk_broker(latest=_Msg(11257, out=True),
                   msgs={11257: _Msg(11257, out=True)})
    with pytest.raises(ValueError, match="наше исходящее"):
        asyncio.run(b.send("hr", "@Burlacou", "x", reply_inbound=11257))
    assert b.client.sent == []


def test_send_without_reply_inbound_refused():
    b = _mk_broker(latest=_Msg(11263, out=False),
                   msgs={11263: _Msg(11263, out=False)})
    with pytest.raises(ValueError, match="исходящие отключены"):
        asyncio.run(b.send("hr", "@Burlacou", "x"))


def test_reply_inbound_message_not_found():
    b = _mk_broker(latest=_Msg(11263, out=False), msgs={})
    with pytest.raises(ValueError, match="не найдено"):
        asyncio.run(b.send("hr", "@Burlacou", "x", reply_inbound=99999))


def test_send_file_still_refused_under_read_only():
    b = _mk_broker(latest=_Msg(11263, out=False),
                   msgs={11263: _Msg(11263, out=False)})
    # send_file при read_only — всегда отказ (двери для файлов нет)
    with pytest.raises(ValueError, match="исходящие отключены"):
        asyncio.run(b.send_file("hr", "@Burlacou", "/tmp/x.pdf"))
