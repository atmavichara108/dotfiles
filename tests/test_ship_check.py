"""Проверка практики целей в ship-check: пустая проверка недопустима."""
import importlib.util
import json
import os

BIN = os.path.expanduser("~/dotfiles/tools/goal/ship-check.py")


def _load():
    spec = importlib.util.spec_from_file_location("ship_check_mod", BIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f)


def test_closed_item_without_evidence_is_violation(tmp_path):
    mod = _load()
    _write(tmp_path / "goals" / "a.json",
           [{"id": "i1", "status": "done", "evidence": ""},
            {"id": "i2", "status": "open"}])
    checked, viol = mod.scan_practice(mod.goal_files(str(tmp_path / "goals")))
    assert checked == 1
    assert viol == ["a.json:i1"]


def test_aggregate_is_scanned(tmp_path):
    mod = _load()
    _write(tmp_path / "goals" / "a.json", [{"id": "i1", "status": "done", "evidence": "rc=0"}])
    _write(tmp_path / "goal.json", [{"id": "i9", "status": "done", "evidence": " "}])
    files = mod.goal_files(str(tmp_path / "goals"), str(tmp_path / "goal.json"))
    checked, viol = mod.scan_practice(files)
    assert checked == 2
    assert viol == ["goal.json:i9"]


def test_missing_aggregate_is_not_error(tmp_path):
    mod = _load()
    checked, viol = mod.scan_practice(mod.goal_files(str(tmp_path), str(tmp_path / "nope.json")))
    assert checked == 0 and viol == []
