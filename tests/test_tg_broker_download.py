#!/usr/bin/env python3
"""Unit-тесты операции download (спека docs/specs/tg-broker-download.md).

Моки, без Telegram: успех image (имя из id+ext, sha256, права, .part),
отказ mime/размера ДО скачивания, нет медиа, не найдено, file.name игнорится.
"""
import asyncio
import hashlib
import importlib.util
import os
import sys
import types

import pytest

BIN = os.path.expanduser("~/dotfiles/scripts/.local/bin")
sys.path.insert(0, BIN)


@pytest.fixture()
def broker_mod(monkeypatch, tmp_path):
    profiles = {
        "ssa": {"name": "ssa", "env_file": "/nonexistent",
                "group_key": "TG_GROUP", "group_default": "-1001",
                "chat_scope": False, "state_dir": str(tmp_path / "ssa-tg")},
    }
    fake_profile = types.SimpleNamespace(
        PROFILES=profiles,
        AUTH_SESSION="~/.local/state/tg-auth/account.session",
        AUTH_LOCK="~/.local/state/tg-auth/broker.lock",
        BROKER_SOCKET="~/.local/state/tg-auth/broker.sock",
        load_env=lambda p: {},
        parse_proxy=lambda s: None,
        profile=lambda name: profiles[name],
    )
    monkeypatch.setitem(sys.modules, "tg_profile", fake_profile)
    spec = importlib.util.spec_from_file_location(
        "tg_broker_dl_test", os.path.join(BIN, "tg-broker.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Doc:
    def __init__(self, mime, size, filename="../../evil.png"):
        self.mime_type = mime
        self.size = size
        self.attributes = [types.SimpleNamespace(file_name=filename)]


class _Msg:
    def __init__(self, mid, doc=None, photo=None):
        self.id = mid
        self.document = doc
        self.photo = photo


def _mk_broker(mod, msg, content=b"data"):
    b = mod.Broker.__new__(mod.Broker)
    b.profiles = {n: {"def": p, "env": {}}
                  for n, p in mod.PROFILES.items()} if hasattr(mod, "PROFILES") else {}
    # профили берём из подменённого tg_profile
    import tg_profile as tp
    b.profiles = {n: {"def": p, "env": {}} for n, p in tp.PROFILES.items()}
    b.entities = {"ssa": -1001}
    b.by_chat = {}
    b.subscribers = []
    b.last_delivered = {}
    b._health_task = None

    class _Client:
        def __init__(self):
            self.download_called = False

        async def get_messages(self, ent, ids=None):
            return msg

        async def download_media(self, m, file=None):
            self.download_called = True
            with open(file, "wb") as f:
                f.write(content)

    b.client = _Client()
    return b


def test_download_image_success(broker_mod, tmp_path):
    msg = _Msg(261, doc=_Doc("image/png", 4))
    b = _mk_broker(broker_mod, msg)
    res = asyncio.run(b.download("ssa", 33, 261))
    assert res["ok"] is True
    assert res["mime"] == "image/png"
    assert res["size"] == 4
    assert res["sha256"] == hashlib.sha256(b"data").hexdigest()
    # имя из id+ext по mime, НЕ из file.name="../../evil.png"
    assert os.path.basename(res["path"]) == "261.png"
    assert "evil" not in res["path"]
    assert res["path"].endswith(os.path.join("files", "33", "261.png"))
    assert oct(os.stat(res["path"]).st_mode & 0o777) == "0o600"
    assert oct(os.stat(os.path.dirname(res["path"])).st_mode & 0o777) == "0o700"
    assert not os.path.exists(res["path"] + ".part")


def test_download_rejects_bad_mime_before_download(broker_mod):
    msg = _Msg(262, doc=_Doc("video/mp4", 100))
    b = _mk_broker(broker_mod, msg)
    with pytest.raises(ValueError, match="вне белого списка"):
        asyncio.run(b.download("ssa", 33, 262))
    assert b.client.download_called is False


def test_download_rejects_oversize_before_download(broker_mod):
    msg = _Msg(263, doc=_Doc("image/png", 21 * 1024 * 1024))
    b = _mk_broker(broker_mod, msg)
    with pytest.raises(ValueError, match="больше лимита"):
        asyncio.run(b.download("ssa", 33, 263))
    assert b.client.download_called is False


def test_download_no_media(broker_mod):
    msg = _Msg(264)  # ни document, ни photo
    b = _mk_broker(broker_mod, msg)
    with pytest.raises(ValueError, match="нет медиа"):
        asyncio.run(b.download("ssa", 33, 264))


def test_download_message_not_found(broker_mod):
    b = _mk_broker(broker_mod, None)
    with pytest.raises(ValueError, match="не найдено"):
        asyncio.run(b.download("ssa", 33, 265))


def test_download_photo_gets_jpeg(broker_mod, tmp_path):
    msg = _Msg(266, photo=object())
    b = _mk_broker(broker_mod, msg)
    res = asyncio.run(b.download("ssa", 33, 266))
    assert res["mime"] == "image/jpeg"
    assert os.path.basename(res["path"]) == "266.jpg"
