#!/usr/bin/env python3
"""wake rate-limit: новое письмо пробивает паузу (дефект 03.12,
«сессии простаивают»); повтор того же набора — пауза; отметка только
после успешного зова."""
import importlib.util
import os

BIN = os.path.expanduser("~/dotfiles/tools/ship-mail")
spec = importlib.util.spec_from_file_location("wake_t", os.path.join(BIN, "wake.py"))
wake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wake)


def test_new_letter_breaks_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path))
    sid = "ses_test"
    assert wake.rate_limited(sid, "a.md") == (False, 0)  # первая попытка
    wake.mark_wake(sid, "a.md")
    limited, left = wake.rate_limited(sid, "a.md")
    assert limited is True and left > 0  # тот же набор — пауза
    # новое письмо (набор изменился) — паузы нет
    assert wake.rate_limited(sid, "a.md\nb.md") == (False, 0)


def test_mark_only_after_success(tmp_path, monkeypatch):
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path))
    sid = "ses_test2"
    # неудачный зов: mark_wake НЕ вызван → следующий не лимитирован
    assert wake.rate_limited(sid, "x.md") == (False, 0)
    assert wake.rate_limited(sid, "x.md") == (False, 0)


def test_legacy_int_state_compatible(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path))
    state = {"ses_old": 1}  # старый формат: int ts (очень давно)
    with open(tmp_path / "ratelimit.json", "w", encoding="utf-8") as f:
        json.dump(state, f)
    assert wake.rate_limited("ses_old", "a.md") == (False, 0)


def test_backoff_grows_and_caps():
    # 15м → 30м → 1ч → 2ч → 4ч → 6ч (потолок)
    assert wake._backoff(1) == 900
    assert wake._backoff(2) == 1800
    assert wake._backoff(3) == 3600
    assert wake._backoff(4) == 7200
    assert wake._backoff(5) == 14400
    assert wake._backoff(6) == 21600
    assert wake._backoff(9) == 21600


def test_mark_increments_same_set_resets_new(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path))
    sid = "ses_bk"
    wake.mark_wake(sid, "a.md\nb.md")
    wake.mark_wake(sid, "a.md\nb.md")
    state = json.load(open(tmp_path / "ratelimit.json", encoding="utf-8"))
    assert state[sid]["n"] == 2  # тот же набор — растёт
    wake.mark_wake(sid, "a.md\nb.md\nc.md")
    state = json.load(open(tmp_path / "ratelimit.json", encoding="utf-8"))
    assert state[sid]["n"] == 1  # новый набор — сброс бэкоффа


def test_find_successor_from_registry(tmp_path, monkeypatch):
    reg = tmp_path / "peer-registry.md"
    reg.write_text(
        "| Отдел X | ses_new123 | agent | path | note: новая сессия после "
        "404 на ses_dead456 |\n", encoding="utf-8")
    monkeypatch.setattr(wake, "PEER_REGISTRY", str(reg))
    assert wake.find_successor("ses_dead456") == "ses_new123"
    assert wake.find_successor("ses_unknown") is None


def test_undeliverable_forwards_after_threshold(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    dead = inbox / "ses_dead"
    dead.mkdir(parents=True)
    (dead / "a.md").write_text("письмо 1", encoding="utf-8")
    (dead / "b.md").write_text("письмо 2", encoding="utf-8")
    reg = tmp_path / "reg.md"
    reg.write_text("| X | ses_alive | a | p | после 404 на ses_dead |\n",
                   encoding="utf-8")
    monkeypatch.setattr(wake, "INBOX_DIR", str(inbox))
    monkeypatch.setattr(wake, "FORWARD_ARCHIVE", str(tmp_path / "archive"))
    monkeypatch.setattr(wake, "PEER_REGISTRY", str(reg))
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path / "wake"))
    for _ in range(3):  # порог 3 отказа
        wake.handle_undeliverable("ses_dead", str(dead), "session not alive (HTTP 404)")
    alive = inbox / "ses_alive"
    assert sorted(p.name for p in alive.iterdir()) == ["a.md", "b.md"]
    fwd = dead / "forwarded"
    assert sorted(p.name for p in fwd.iterdir()) == ["a.md", "b.md"]
    # оригиналы не удалены, в корне мёртвого ящика их нет (не спамят)
    assert not list(dead.glob("*.md"))


def test_undeliverable_orphan_without_successor(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    dead = inbox / "ses_dead2"
    dead.mkdir(parents=True)
    (dead / "a.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(wake, "INBOX_DIR", str(inbox))
    monkeypatch.setattr(wake, "FORWARD_ARCHIVE", str(tmp_path / "archive"))
    monkeypatch.setattr(wake, "PEER_REGISTRY", str(tmp_path / "none.md"))
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path / "wake"))
    for _ in range(3):
        wake.handle_undeliverable("ses_dead2", str(dead), "404")
    # письмо осталось в ящике (не удалено), помечено orphan в state
    assert (dead / "a.md").exists()
    state = wake._und_load()
    assert state["ses_dead2"]["orphan"] is True


def test_deleted_without_ack_detected(tmp_path, monkeypatch):
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path / "wake"))
    box = tmp_path / "box"
    box.mkdir()
    wake.check_deleted_without_ack("ses_x", str(box), 10)  # базовая точка
    wake.check_deleted_without_ack("ses_x", str(box), 9)   # удалено, read нет
    import json
    rows = [json.loads(l) for l in
            open(tmp_path / "wake" / "journal.jsonl", encoding="utf-8")]
    assert any(r.get("result") == "deleted-without-ack" for r in rows)


def test_ack_not_flagged(tmp_path, monkeypatch):
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path / "wake"))
    box = tmp_path / "box"
    (box / "read").mkdir(parents=True)
    wake.check_deleted_without_ack("ses_y", str(box), 10)
    # ack: одно письмо ушло в read/, писем стало 9
    (box / "read" / "one.md").write_text("x", encoding="utf-8")
    wake.check_deleted_without_ack("ses_y", str(box), 9)
    import json
    jpath = tmp_path / "wake" / "journal.jsonl"
    rows = ([json.loads(l) for l in open(jpath, encoding="utf-8")]
            if jpath.exists() else [])
    assert not any(r.get("result") == "deleted-without-ack" for r in rows)


def test_forward_keeps_archive_copy(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    dead = inbox / "ses_dead3"
    dead.mkdir(parents=True)
    (dead / "a.md").write_text("x", encoding="utf-8")
    reg = tmp_path / "reg.md"
    reg.write_text("| X | ses_alive3 | a | p | после 404 на ses_dead3 |\n",
                   encoding="utf-8")
    monkeypatch.setattr(wake, "INBOX_DIR", str(inbox))
    monkeypatch.setattr(wake, "FORWARD_ARCHIVE", str(tmp_path / "archive"))
    monkeypatch.setattr(wake, "PEER_REGISTRY", str(reg))
    monkeypatch.setattr(wake, "WAKE_DIR", str(tmp_path / "wake"))
    for _ in range(3):
        wake.handle_undeliverable("ses_dead3", str(dead), "404")
    assert (tmp_path / "archive" / "ses_dead3" / "a.md").exists()
    assert (dead / "forwarded" / "a.md").exists()


def test_invite_text_forbids_rm():
    src = open(os.path.join(BIN, "wake.py"), encoding="utf-8").read()
    assert "НЕ удаляй" in src
    assert "ship-mail.sh ack" in src
