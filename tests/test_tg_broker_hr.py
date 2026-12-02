#!/usr/bin/env python3
"""Юнит-тесты профиля hr в tg-broker (без живого Telegram).

Проверяется контракт: белый список targets.json (читается на каждый запрос),
обязательный target для hr, операция send_file, отказ без сети для чужих адресов.

Запуск:
    python3 -m pytest tests/test_tg_broker_hr.py -q
    python3 tests/test_tg_broker_hr.py
"""
import asyncio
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


tg_profile = load_module("tg_profile", os.path.join(BIN, "tg_profile.py"))
tg_broker = load_module("tg_broker", os.path.join(BIN, "tg-broker.py"))
Broker = tg_broker.Broker


class StubEnt:
    def __init__(self, target):
        self.id = abs(hash(str(target))) % 1000000 + 1000000
        self.title = str(target)
        self.username = str(target).lstrip("@")


class StubSent:
    def __init__(self, mid):
        self.id = mid


class StubMsg:
    def __init__(self, mid, text="hello", out=False):
        self.id = mid
        self.text = text
        self.raw_text = text
        self.date = None
        self.out = out
        self.sender = None
        self.sender_id = None
        self.reply_to = None
        self.document = None
        self.photo = None


class StubClient:
    """Подмена Telethon-клиента: фиксирует обращения, не ходит в сеть."""
    def __init__(self):
        self.resolved = []      # цели, по которым был get_entity (сеть)
        self.sent = []          # (ent, text, kwargs)
        self.sent_files = []    # (path, caption)
        self.iterated = []      # iter_messages вызовы
        self.fail_entity = None

    async def get_entity(self, target):
        self.resolved.append(target)
        if self.fail_entity:
            raise self.fail_entity
        return StubEnt(target)

    async def iter_messages(self, ent, limit=None, min_id=0, **kwargs):
        self.iterated.append((ent, limit, min_id))
        yield StubMsg(1)

    async def send_message(self, ent, text, **kwargs):
        self.sent.append((ent, text, kwargs))
        return StubSent(42)

    async def get_participants(self, ent, filter=None):
        return []

    async def send_file(self, ent, path, caption=None):
        self.sent_files.append((path, caption))
        return StubSent(7)


async def call_handle(broker, req):
    """Прогнать запрос через broker.handle и вернуть ответ как dict."""
    buf = bytearray()

    class W:
        def write(self, data):
            buf.extend(data)

        async def drain(self):
            pass

        def close(self):
            pass

    class R:
        async def readline(self):
            return (json.dumps(req) + "\n").encode()

    await broker.handle(R(), W())
    return json.loads(bytes(buf))


def make_broker(targets_file, targets):
    broker = Broker()                      # конструктор: без сети, без сессии
    broker.profiles["hr"]["def"]["targets_file"] = str(targets_file)
    with open(targets_file, "w", encoding="utf-8") as f:
        json.dump({"targets": targets}, f)
    broker.client = StubClient()
    return broker


def test_construct_no_hr_entity():
    """Брокер стартует с профилем hr без чата в env — не падает, hr нет в entities."""
    broker = Broker()
    assert "hr" not in broker.entities
    assert broker.profiles["hr"]["def"]["targeted"] is True
    assert broker.profiles["hr"]["def"]["chat_scope"] is True
    assert broker.profiles["hr"]["def"]["allow_dm"] is True


def test_read_whitelisted_username_ok(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota", "1234567890"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "@msk_rabota", "limit": 5}))
    assert res["ok"] is True, res
    assert res["count"] == 1
    assert res["messages"][0]["text"] == "hello"
    # резолв сущности по сети произошёл только после белого списка
    assert "@msk_rabota" in broker.client.resolved or "msk_rabota" in broker.client.resolved


def test_read_whitelisted_numeric_id_ok(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["1234567890"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "1234567890", "limit": 5}))
    assert res["ok"] is True, res
    assert 1234567890 in broker.client.resolved


def test_read_foreign_username_refused_no_network(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "@chuzhoy"}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []  # без обращения к сети


def test_read_foreign_id_refused_no_network(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "999999999"}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []


def test_read_missing_target_refused(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr"}))  # нет target
    assert res["ok"] is False
    assert "обязательна" in res["error"]
    assert broker.client.resolved == []


def test_send_hr_requires_target(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "@msk_rabota", "text": "в"}))
    assert res["ok"] is True, res
    assert res["target"] == "@msk_rabota"
    assert len(broker.client.sent) == 1


def test_send_file_missing_path_refused(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "send_file", "profile": "hr", "target": "@msk_rabota",
        "path": "/tmp/opencode/does-not-exist-xyz.bin"}))
    assert res["ok"] is False
    assert "не существует" in res["error"]
    # цель была в белом списке, поэтому резолв сущности (сеть) допустим;
    # отказ без сети гарантирован только для не-белых адресов (см. иные тесты)


def test_send_file_relative_path_refused(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "send_file", "profile": "hr", "target": "@msk_rabota",
        "path": "relative/file.bin"}))
    assert res["ok"] is False
    assert "абсолютным" in res["error"]


def test_send_file_ok_returns_name_and_size(tmp_path):
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    p = tmp_path / "resume.pdf"
    content = b"%PDF-1.4 stub content"
    p.write_bytes(content)
    res = asyncio.run(call_handle(broker, {
        "op": "send_file", "profile": "hr", "target": "@msk_rabota",
        "path": str(p), "caption": "резюме"}))
    assert res["ok"] is True, res
    assert res["file"] == "resume.pdf"
    assert res["size"] == len(content)
    assert len(broker.client.sent_files) == 1
    assert broker.client.sent_files[0][1] == "резюме"


def _patch_session(tmp_path):
    """Перенаправляет константы сессии на временный файл; возвращает restore.

    Патчит tg_broker.tg_profile — тот же объект модуля, который использует
    _session_inodes() внутри tg-broker (import tg_profile внутри файла создаёт
    свою копию, поэтому патчить test-уровень tg_profile бесполезно).
    """
    session = tmp_path / "account.session"
    session.write_bytes(b"stub-session-key")
    prof_mod = tg_broker.tg_profile
    orig_AUTH_SESSION = prof_mod.AUTH_SESSION
    orig_profiles = {name: dict(prof) for name, prof in prof_mod.PROFILES.items()}
    prof_mod.AUTH_SESSION = str(session)
    for prof in prof_mod.PROFILES.values():
        prof["session"] = str(session)

    def restore():
        prof_mod.AUTH_SESSION = orig_AUTH_SESSION
        for name, prof in prof_mod.PROFILES.items():
            prof.clear()
            prof.update(orig_profiles[name])

    return restore, str(session)


def test_send_file_session_hardlink_refused(tmp_path):
    """Жёсткая ссылка на файл сессии — отказ до сети, содержимое не уходит."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    restore, session = _patch_session(tmp_path)
    try:
        hl_dir = tmp_path / "hl"
        hl_dir.mkdir()
        hardlink = hl_dir / "account.session.link"
        os.link(session, hardlink)  #same inode, same volume, another directory
        res = asyncio.run(call_handle(broker, {
            "op": "send_file", "profile": "hr", "target": "@msk_rabota",
            "path": str(hardlink)}))
        assert res["ok"] is False, res
        assert "сесси" in res["error"].lower()
        assert broker.client.sent_files == []  # в сеть ничего не ушло
    finally:
        restore()


def test_send_file_regular_file_ok(tmp_path):
    """Обычный файл из той же директории — проходит (негативный контроль)."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    restore, session = _patch_session(tmp_path)
    try:
        other = tmp_path / "resume.pdf"
        other.write_bytes(b"%PDF-1.4 stub")
        res = asyncio.run(call_handle(broker, {
            "op": "send_file", "profile": "hr", "target": "@msk_rabota",
            "path": str(other)}))
        assert res["ok"] is True, res
        assert res["file"] == "resume.pdf"
        assert len(broker.client.sent_files) == 1
    finally:
        restore()


def test_targets_file_reread_each_request(tmp_path):
    """Правка файла действует без рестарта службы."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "@newfeed"}))
    assert res["ok"] is False
    with open(tf, "w", encoding="utf-8") as f:
        json.dump({"targets": ["@msk_rabota", "@newfeed"]}, f)
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "@newfeed"}))
    assert res["ok"] is True, res


def test_old_profile_not_whitelisted(tmp_path):
    """Старые профили (ssa) — без целевого белого списка, старый режим."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    broker.client = StubClient()
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "ssa", "target": 33, "limit": 3}))
    assert "обязательна" not in str(res)
    assert "белом списке" not in str(res)


def test_admins_hr_foreign_refused_no_network(tmp_path):
    """admins для hr с чатом вне белого списка — отказ, клиент не вызывался."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "admins", "profile": "hr", "chat": "@chuzhoy"}))
    assert res["ok"] is False
    assert broker.client.resolved == []  # без обращения к сети


def test_admins_hr_whitelisted_ok(tmp_path):
    """admins для hr с чатом из белого списка — проходит."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "admins", "profile": "hr", "chat": "@msk_rabota"}))
    assert res["ok"] is True, res
    assert "users" in res
    assert broker.client.resolved == ["msk_rabota"]


def test_admins_hr_numeric_ok(tmp_path):
    """admins для hr с числовым чатом из белого списка — проходит."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["1234567890"])
    res = asyncio.run(call_handle(broker, {
        "op": "admins", "profile": "hr", "chat": 1234567890}))
    assert res["ok"] is True, res


def test_admins_ssa_old_behavior(tmp_path):
    """Регрессия: ssa — admins работает как раньше, белый список не применяется."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "admins", "profile": "ssa", "chat": 33}))
    assert res["ok"] is True, res
    assert broker.client.resolved == [33]


def test_send_file_symlink_refused(tmp_path):
    """send_file по симлинку на существующий файл — отказ, файл не ушёл."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    real = tmp_path / "real.bin"
    real.write_bytes(b"data")
    link = tmp_path / "link.bin"
    os.symlink(real, link)
    res = asyncio.run(call_handle(broker, {
        "op": "send_file", "profile": "hr", "target": "@msk_rabota",
        "path": str(link)}))
    assert res["ok"] is False
    assert "отказ" in res["error"]
    assert broker.client.sent_files == []


def test_send_file_forbidden_root_refused(tmp_path):
    """send_file из запрещённого корня (tg-auth, .secrets, ...) — отказ."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    secret = os.path.expanduser("~/.secrets/id_ed25519")
    res = asyncio.run(call_handle(broker, {
        "op": "send_file", "profile": "hr", "target": "@msk_rabota",
        "path": secret}))
    assert res["ok"] is False
    assert "запрещён" in res["error"] or "корне" in res["error"]


def test_read_send_resolve_normalized(tmp_path):
    """read/send резолвят нормализованный адрес ("@Name " -> "name")."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["name"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "@Name ", "limit": 1}))
    assert res["ok"] is True, res
    assert broker.client.resolved == ["name"], broker.client.resolved

    broker.client = StubClient()
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "@Name ", "text": "в"}))
    assert res["ok"] is True, res
    assert broker.client.resolved == ["name"], broker.client.resolved


if __name__ == "__main__":
    import inspect
    import pathlib
    import tempfile
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = failed = 0
    for fn in fns:
        try:
            with tempfile.TemporaryDirectory() as td:
                os.environ.pop("TG_PROFILE", None)
                sig = inspect.signature(fn)
                if len(sig.parameters) >= 1:
                    fn(pathlib.Path(td))
                else:
                    fn()
            passed += 1
            print(f"PASS {fn.__name__}")
        except Exception:
            failed += 1
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
