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
import time
from unittest.mock import patch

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


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _clear_read_only_for_mechanics(monkeypatch):
    """Этот модуль тестирует МЕХАНИКУ send/клапана/белых списков, а не флаг
    read_only (он покрыт tests/test_tg_broker_readonly.py). Снимаем флаг
    с копий профилей на время тестов; monkeypatch вернёт как было."""
    for prof in tg_broker.tg_profile.PROFILES.values():
        monkeypatch.delitem(prof, "read_only", raising=False)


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


class StubSender:
    """Автор сообщения для LiveClient: username и/или числовой id."""
    def __init__(self, username=None, id=None):
        self.username = username
        self.id = id


class LiveClient(StubClient):
    """iter_messages отдаёт сообщения с заданными авторами (без сети)."""
    def __init__(self, senders=()):
        super().__init__()
        self.senders = list(senders)

    async def iter_messages(self, ent, limit=None, min_id=0, **kwargs):
        self.iterated.append((ent, limit, min_id))
        for seq, sender in enumerate(self.senders, 1):
            m = StubMsg(seq)
            m.sender = sender
            yield m


def _write_observed(path, records):
    """Написать записи в журнал наблюдений напрямую (для управления ts)."""
    with open(path, "a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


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
    # Состояние профиля hr — во временной директории теста: тесты не пишут в
    # реальный ~/.local/state/hr-tg и не видят записи друг друга.
    state_dir = str(targets_file.parent)
    # журнал отправок пишется в state_dir профиля — тоже во временный
    broker.profiles["hr"]["def"]["state_dir"] = state_dir
    tg_broker.OBSERVED_PATH = os.path.join(state_dir, "observed.jsonl")
    tg_broker.SEND_COUNTER_PATH = os.path.join(state_dir, "send-counter.json")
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


def test_read_writes_observed_journal(tmp_path):
    """read белого чата фиксирует авторов в observed.jsonl без текста и имён."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    broker.client = LiveClient(senders=[
        StubSender(username="Novy_Author"),
        StubSender(id=555555),
        StubSender(),  # без адреса — в журнал не попадает
    ])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "@msk_rabota", "limit": 5}))
    assert res["ok"] is True, res
    assert res["count"] == 3
    obs_path = tg_broker.OBSERVED_PATH
    assert os.path.exists(obs_path)
    assert (os.stat(obs_path).st_mode & 0o777) == 0o600, oct(
        os.stat(obs_path).st_mode & 0o777)
    recs = [json.loads(line) for line in open(obs_path, encoding="utf-8")]
    assert len(recs) == 2
    for rec in recs:
        assert set(rec) == {"ts", "target", "source", "kind"}, rec
        assert rec["kind"] == "message"
        assert rec["source"] == "msk_rabota"
        assert isinstance(rec["ts"], int)
        assert "text" not in rec and "from" not in rec
    assert {r["target"] for r in recs} == {"novy_author", "555555"}


def test_send_to_observed_within_3_days(tmp_path):
    """Адрес из журнала наблюдений (младше 3 суток) разрешён для send."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    _write_observed(obs_path, [{
        "ts": int(time.time()), "target": "chuzhoy_avtor",
        "source": "msk_rabota", "kind": "message"}])
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "chuzhoy_avtor", "text": "в"}))
    assert res["ok"] is True, res
    assert "chuzhoy_avtor" in broker.client.resolved


def test_send_to_observed_older_than_3_days_refused(tmp_path):
    """Адрес старше 3 суток в журнале — отказ «не в белом списке» до сети."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    _write_observed(obs_path, [{
        "ts": int(time.time()) - 259200 - 1,
        "target": "stale_avtor", "source": "msk_rabota", "kind": "message"}])
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "stale_avtor", "text": "в"}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []  # до сети не дошло


def test_read_observed_older_than_7_days_refused(tmp_path):
    """read ЛС, наблюдаемого старше 7 суток — отказ до сети."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    _write_observed(obs_path, [{
        "ts": int(time.time()) - 604800 - 1,
        "target": "stale_dm", "source": "stale_dm", "kind": "message"}])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "hr", "target": "stale_dm", "limit": 5}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []  # до сети не дошло


def test_send_to_observed_exactly_3_days_ok(tmp_path):
    """Адрес ровно 259200 с назад в журнале — проходит (граница включительно)."""
    fixed_now = 1735689600  # фиксированная «текущая» точка: граница не рассинхронится
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    with patch.object(tg_broker.time, "time", return_value=fixed_now):
        _write_observed(obs_path, [{
            "ts": fixed_now - 259200,
            "target": "exact_3days", "source": "msk_rabota", "kind": "message"}])
        res = asyncio.run(call_handle(broker, {
            "op": "send", "profile": "hr", "target": "exact_3days", "text": "в"}))
    assert res["ok"] is True, res
    assert "exact_3days" in broker.client.resolved


def test_read_to_observed_exactly_7_days_ok(tmp_path):
    """Адрес ровно 604800 с назад в журнале — read проходит (граница включительно)."""
    fixed_now = 1735689600
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    with patch.object(tg_broker.time, "time", return_value=fixed_now):
        _write_observed(obs_path, [{
            "ts": fixed_now - 604800,
            "target": "exact_7days", "source": "exact_7days", "kind": "message"}])
        broker.client = LiveClient(senders=[StubSender(username="ExactAuthor")])
        res = asyncio.run(call_handle(broker, {
            "op": "read", "profile": "hr", "target": "exact_7days", "limit": 5}))
    assert res["ok"] is True, res
    assert res["count"] == 1
    assert broker.client.resolved == ["exact_7days"]


def test_send_to_observed_future_ts_refused(tmp_path):
    """ts в будущем (ручная порча журнала) не проходит окно — отказ до сети."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    _write_observed(obs_path, [{
        "ts": int(time.time()) + 3600,
        "target": "from_future", "source": "from_future", "kind": "message"}])
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "from_future", "text": "в"}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []  # до сети не дошло


def test_journal_rotation_keeps_tail(tmp_path):
    """При превышении 20 000 строк в журнале остаются последние 5000 + новая запись."""
    obs_path = tg_broker.OBSERVED_PATH
    with open(obs_path, "w", encoding="utf-8") as f:
        for i in range(25000):
            f.write(json.dumps({"ts": i, "target": f"t{i}",
                                "source": "s", "kind": "message"}) + "\n")
    tg_broker._append_jsonl(obs_path, [{"ts": int(time.time()),
                                        "target": "last_one", "source": "s",
                                        "kind": "message"}])
    lines = open(obs_path, encoding="utf-8").readlines()
    assert len(lines) == tg_broker.JOURNAL_KEEP_LINES + 1, len(lines)
    assert json.loads(lines[-1])["target"] == "last_one"
    assert (os.stat(obs_path).st_mode & 0o777) == 0o600, oct(
        os.stat(obs_path).st_mode & 0o777)


def test_send_daily_limit_15(tmp_path):
    """Обратный клапан: 15 отправок в сутки — ok, 16-я — отказ без сети."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    cnt_path = tg_broker.SEND_COUNTER_PATH
    today = time.strftime("%Y-%m-%d", time.gmtime())
    for i in range(15):
        res = asyncio.run(call_handle(broker, {
            "op": "send", "profile": "hr", "target": "@msk_rabota",
            "text": f"сообщение {i}"}))
        assert res["ok"] is True, res
    data = json.load(open(cnt_path, encoding="utf-8"))
    assert data.get(today) == 15, data
    broker.client = StubClient()  # 16-я отправка — без вызовов в сеть
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "@msk_rabota",
        "text": "лимит"}))
    assert res["ok"] is False
    assert "суточный лимит 15 отправок исчерпан" in res["error"]
    assert broker.client.resolved == []
    assert json.load(open(cnt_path, encoding="utf-8")).get(today) == 15


def test_send_failure_returns_slot(tmp_path):
    """Неуспешная отправка возвращает слот: 14 → 14, а не 15."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    cnt_path = tg_broker.SEND_COUNTER_PATH
    today = time.strftime("%Y-%m-%d", time.gmtime())
    with open(cnt_path, "w", encoding="utf-8") as f:
        json.dump({today: 14}, f)
    broker.client.fail_entity = RuntimeError("сеть не доступна")
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "@msk_rabota", "text": "в"}))
    assert res["ok"] is False
    assert json.load(open(cnt_path, encoding="utf-8")).get(today) == 14
    # слот освобождён — следующая отправка проходит и счётчик становится 15
    broker.client = StubClient()
    res = asyncio.run(call_handle(broker, {
        "op": "send", "profile": "hr", "target": "@msk_rabota", "text": "в"}))
    assert res["ok"] is True, res
    assert json.load(open(cnt_path, encoding="utf-8")).get(today) == 15


def test_send_concurrent_at_limit_one_passes(tmp_path):
    """Два параллельных send при счётчике 14: проходит ровно один, счётчик 15."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    cnt_path = tg_broker.SEND_COUNTER_PATH
    today = time.strftime("%Y-%m-%d", time.gmtime())
    with open(cnt_path, "w", encoding="utf-8") as f:
        json.dump({today: 14}, f)

    async def one_send(i):
        return await call_handle(broker, {
            "op": "send", "profile": "hr", "target": "@msk_rabota",
            "text": f"параллельно {i}"})

    async def gather_sends():
        return await asyncio.gather(one_send(1), one_send(2))

    results = asyncio.run(gather_sends())
    ok = [r for r in results if r.get("ok") is True]
    refused = [r for r in results if r.get("ok") is not True]
    assert len(ok) == 1, results
    assert len(refused) == 1, results
    assert "суточный лимит 15 отправок исчерпан" in refused[0]["error"]
    assert json.load(open(cnt_path, encoding="utf-8")).get(today) == 15
    # в сеть ушёл ровно один резолв
    assert broker.client.resolved == ["msk_rabota"], broker.client.resolved


def test_send_valve_unavailable_fail_closed(tmp_path):
    """Каталог состояния недоступен — отказ до сети, клиент не вызывался."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    blocker = tmp_path / "hr-tg-blocker"
    blocker.write_text("not a directory")  # там файл, а не каталог состояния
    tg_broker.HR_STATE_DIR = str(blocker)
    tg_broker.SEND_COUNTER_PATH = os.path.join(str(blocker),
                                               "send-counter.json")
    try:
        res = asyncio.run(call_handle(broker, {
            "op": "send", "profile": "hr", "target": "@msk_rabota", "text": "в"}))
        assert res["ok"] is False, res
        assert "клапан отправок недоступен" in res["error"], res
        assert "отправка отклонена" in res["error"]
        assert broker.client.resolved == []  # до сети не дошло
    finally:
        tg_broker.HR_STATE_DIR = os.path.expanduser("~/.local/state/hr-tg")
        tg_broker.SEND_COUNTER_PATH = os.path.join(tg_broker.HR_STATE_DIR,
                                                   "send-counter.json")


def test_chat_info_whitelisted_ok(tmp_path):
    """chat_info для чата из белого списка — ok, без наблюдения в журнале."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    expected = StubEnt("msk_rabota")  # резолв идёт нормализованного адреса
    res = asyncio.run(call_handle(broker, {
        "op": "chat_info", "profile": "hr", "target": "@msk_rabota"}))
    assert res["ok"] is True, res
    assert res["id"] == expected.id
    assert res["title"] == expected.title  # резолв идёт нормализованного адреса msk_rabota
    assert res["kind"] in ("user", "chat", "channel")
    assert "participants" in res


def test_chat_info_observed_dm_refused(tmp_path):
    """chat_info недопустим для наблюдённого адреса (не из белого списка)."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    obs_path = tg_broker.OBSERVED_PATH
    _write_observed(obs_path, [{
        "ts": int(time.time()), "target": "observed_dm",
        "source": "observed_dm", "kind": "message"}])
    res = asyncio.run(call_handle(broker, {
        "op": "chat_info", "profile": "hr", "target": "observed_dm"}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []  # до сети не дошло


def test_chat_info_foreign_refused_no_network(tmp_path):
    """chat_info для чужого адреса — отказ до сети."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "chat_info", "profile": "hr", "target": "@chuzhoy"}))
    assert res["ok"] is False
    assert "не в белом списке" in res["error"]
    assert broker.client.resolved == []  # до сети не дошло


def test_ssa_does_not_create_journal_or_counter(tmp_path):
    """Регрессия: профиль ssa не ведёт журнал наблюдений и счётчик отправок."""
    tf = tmp_path / "targets.json"
    broker = make_broker(tf, ["@msk_rabota"])
    res = asyncio.run(call_handle(broker, {
        "op": "read", "profile": "ssa", "target": 33, "limit": 3}))
    assert "обязательна" not in str(res)
    assert "белом списке" not in str(res)
    assert not os.path.exists(tg_broker.OBSERVED_PATH)
    assert not os.path.exists(tg_broker.SEND_COUNTER_PATH)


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
