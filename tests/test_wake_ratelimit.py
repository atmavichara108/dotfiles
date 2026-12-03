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
