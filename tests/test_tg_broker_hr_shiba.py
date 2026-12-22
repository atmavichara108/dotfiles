#!/usr/bin/env python3
"""Юнит-тесты «шины для рекрутинга» в профиле hr (без живого Telegram).

Слово владельца 22.12 через Смотрителя HR (hr-ic-broker-shiba-1222):
капитанский портал, топик 332, сообщения 465–469 (5 mp4) — профилю hr
разрешено ЧТЕНИЕ только этого топика портала и выгрузка mp4 (лимит 20 МБ
сохранён). Прочие топики портала и прочие профили — по-прежнему отказ.

Запуск:
    python3 -m pytest tests/test_tg_broker_hr_shiba.py -q
"""
import asyncio
import importlib.util
import json
import os
import sys
import types

BIN = os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                   "scripts", ".local", "bin"))
sys.path.insert(0, BIN)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tg_profile = load_module("tg_profile_shiba", os.path.join(BIN, "tg_profile.py"))
tg_broker = load_module("tg_broker_shiba", os.path.join(BIN, "tg-broker.py"))
Broker = tg_broker.Broker

PORTAL = "-1003786610623"


def _reply(topic):
    return types.SimpleNamespace(reply_to_top_id=None, forum_topic=True,
                                 reply_to_msg_id=topic, quote_text=None,
                                 quote_offset=None)


class _Msg:
    def __init__(self, mid, text="hello", topic=332, doc=None):
        self.id = mid
        self.text = text
        self.raw_text = text
        self.date = None
        self.out = False
        self.sender = None
        self.sender_id = None
        self.reply_to = _reply(topic) if topic is not None else None
        self.document = doc
        self.photo = None


class _Doc:
    def __init__(self, mime="video/mp4", size=14679074,
                 filename="Screen_Recording_20261124_141931.mp4"):
        self.mime_type = mime
        self.size = size
        self.attributes = [types.SimpleNamespace(file_name=filename)]


class _Client:
    def __init__(self, msg=None):
        self.resolved = []
        self.iterated = []
        self.downloaded = False
        self.msg = msg

    async def get_entity(self, target):
        self.resolved.append(target)
        return types.SimpleNamespace(id=-100999, title="портал")

    async def iter_messages(self, ent, limit=None, min_id=0, **kwargs):
        self.iterated.append({"limit": limit, "min_id": min_id, **kwargs})
        yield _Msg(465, "Пример поиска заказчиков в ВКонтакте")

    async def get_messages(self, ent, ids=None):
        return self.msg

    async def download_media(self, m, file=None):
        self.downloaded = True
        with open(file, "wb") as f:
            f.write(b"mp4data")


def _mk(tmp_path, msg=None):
    tf = tmp_path / "targets.json"
    # портал НЕ в targets.json: только read-scoped (topic_scoped_targets)
    tf.write_text(json.dumps({"targets": ["@msk_rabota"]}), encoding="utf-8")
    b = Broker()
    b.profiles["hr"]["def"]["targets_file"] = str(tf)
    b.profiles["hr"]["def"]["state_dir"] = str(tmp_path / "hr-tg")
    tg_broker.OBSERVED_PATH = str(tmp_path / "observed.jsonl")
    tg_broker.SEND_COUNTER_PATH = str(tmp_path / "send-counter.json")
    b.client = _Client(msg)
    return b


def test_hr_read_portal_topic_332_ok(tmp_path):
    b = _mk(tmp_path)
    res = asyncio.run(b.read("hr", PORTAL, limit=5, topic="332"))
    assert res["ok"] is True
    assert res["messages"][0]["topic"] == 332
    # фильтр топика ушёл в iter_messages
    assert b.client.iterated[0].get("reply_to") == 332


def test_hr_read_portal_without_topic_refused_no_network(tmp_path):
    b = _mk(tmp_path)
    try:
        asyncio.run(b.read("hr", PORTAL, limit=5))
        assert False, "ожидали отказ"
    except ValueError as exc:
        assert "только в топиках [332]" in str(exc)
    assert b.client.resolved == []  # до сети не дошли


def test_hr_read_portal_other_topic_refused(tmp_path):
    b = _mk(tmp_path)
    try:
        asyncio.run(b.read("hr", PORTAL, limit=5, topic=999))
        assert False, "ожидали отказ"
    except ValueError as exc:
        assert "только в топиках [332]" in str(exc)
    assert b.client.resolved == []


def test_hr_read_other_target_without_topic_still_ok(tmp_path):
    # обычные leadgen-цели hr читаются как раньше — без topic
    b = _mk(tmp_path)
    res = asyncio.run(b.read("hr", "@msk_rabota", limit=5))
    assert res["ok"] is True
    assert "reply_to" not in b.client.iterated[0]


def test_hr_download_mp4_from_topic_332_ok(tmp_path):
    msg = _Msg(465, doc=_Doc())
    b = _mk(tmp_path, msg=msg)
    res = asyncio.run(b.download("hr", PORTAL, 465))
    assert res["ok"] is True
    assert res["mime"] == "video/mp4"
    assert os.path.basename(res["path"]) == "465.mp4"
    assert res["path"].endswith(os.path.join("files", PORTAL, "465.mp4"))
    assert res["size"] == len(b"mp4data")


def test_hr_send_to_portal_still_refused_no_network(tmp_path, monkeypatch):
    # политика записи не расширена: scoped-цель разрешена только на чтение
    b = _mk(tmp_path)
    monkeypatch.setattr(tg_broker, "_reserve_send_slot", lambda: True)
    monkeypatch.setattr(tg_broker, "_release_send_slot", lambda: True)
    try:
        asyncio.run(b.send("hr", PORTAL, "текст"))
        assert False, "ожидали отказ"
    except ValueError as exc:
        assert "не в белом списке" in str(exc)
    assert b.client.resolved == []


def test_hr_download_msg_outside_allowed_topic_refused(tmp_path):
    msg = _Msg(999, topic=999, doc=_Doc())
    b = _mk(tmp_path, msg=msg)
    try:
        asyncio.run(b.download("hr", PORTAL, 999))
        assert False, "ожидали отказ"
    except ValueError as exc:
        assert "вне разрешённых топиков [332]" in str(exc)
    assert b.client.downloaded is False


def test_hr_download_mp4_too_large_still_refused(tmp_path):
    msg = _Msg(466, doc=_Doc(size=21 * 1024 * 1024))
    b = _mk(tmp_path, msg=msg)
    try:
        asyncio.run(b.download("hr", PORTAL, 466))
        assert False, "ожидали отказ"
    except ValueError as exc:
        assert "больше лимита" in str(exc)
    assert b.client.downloaded is False


def test_discussion_resolves_comment_target(tmp_path):
    """Комментарий = send в дискуссию канала с reply_to; op discussion даёт
    chat_id дискуссии и message_id обсуждения поста."""
    b = _mk(tmp_path)

    class _C:
        async def get_entity(self, target):
            return types.SimpleNamespace(id=12345)

        async def __call__(self, req):
            return types.SimpleNamespace(messages=[
                types.SimpleNamespace(
                    id=777,
                    peer_id=types.SimpleNamespace(channel_id=1234567))])

    b.client = _C()
    res = asyncio.run(b.discussion("ssa", "@chan", 10))
    assert res == {"ok": True, "chat_id": -1001234567, "message_id": 777}
