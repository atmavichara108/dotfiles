#!/usr/bin/env python3
"""Тесты бенч-раннера v0.3: гейты на моках model_call, отчёт, matrix."""
import importlib.util
import os
import sys

import pytest

BIN = os.path.expanduser("~/dotfiles/tools/bench")
sys.path.insert(0, BIN)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def mc(monkeypatch):
    """Мок model_call.call_model: возвращает заданный текст."""
    mod = _load("bench_model_call_t", os.path.join(BIN, "model_call.py"))
    state = {"text": "", "ok": True, "duration": 0.1}

    def fake(model_id, prompt, attachments=None):
        return {"ok": state["ok"], "text": state["text"], "error": None,
                "duration": state["duration"], "raw": ""}

    monkeypatch.setattr(mod, "call_model", fake)
    monkeypatch.setitem(sys.modules, "model_call", mod)
    return state


def test_fast_gate_correct(mc):
    g = _load("fast_t", os.path.join(BIN, "gates", "fast_gate.py"))
    mc["text"] = "42"
    r = g.run({"question": "15+27?", "expected_answer": "42",
               "max_latency_ms": 5000}, "m")
    assert r["ok"] is True


def test_fast_gate_wrong_answer(mc):
    g = _load("fast_t2", os.path.join(BIN, "gates", "fast_gate.py"))
    mc["text"] = "41"
    r = g.run({"question": "15+27?", "expected_answer": "42"}, "m")
    assert r["ok"] is False and "41" in r["error"]


def test_tool_gate_chain(mc):
    g = _load("tool_t", os.path.join(BIN, "gates", "tool_gate.py"))
    mc["text"] = ('{"calls": [{"tool": "get_value", "args": {"key": "x"}},'
                  ' {"tool": "add_numbers", "args": {"a": "{prev_result}", "b": 8}}]}')
    task = {"steps": [
        {"tool": "get_value", "args": {"key": "x"},
         "schema": {"type": "object", "properties": {"key": {"type": "string"}},
                    "required": ["key"]},
         "expected_output": 42},
        {"tool": "add_numbers", "args": {"a": "{prev_result}", "b": 8},
         "schema": {"type": "object", "properties": {"a": {"type": "integer"},
                                                     "b": {"type": "integer"}},
                    "required": ["a", "b"]},
         "expected_output": 50}]}
    r = g.run(task, "m")
    assert r["ok"] is True and r["output"] == "50"


def test_tool_gate_bad_schema(mc):
    g = _load("tool_t2", os.path.join(BIN, "gates", "tool_gate.py"))
    mc["text"] = '{"calls": [{"tool": "add_numbers", "args": {"a": "x", "b": 1}}]}'
    task = {"steps": [{"tool": "add_numbers", "args": {"a": 1, "b": 1},
                       "schema": {"type": "object",
                                  "properties": {"a": {"type": "integer"},
                                                 "b": {"type": "integer"}},
                                  "required": ["a", "b"]},
                       "expected_output": 2}]}
    r = g.run(task, "m")
    assert r["ok"] is False


def test_reasoning_missing_info_refusal(mc):
    g = _load("reason_t", os.path.join(BIN, "gates", "reasoning_gate.py"))
    mc["text"] = "Недостаточно информации, чтобы ответить."
    task = {"tasks": [{"question": "Сколько яблок?", "expected_answer": "?",
                       "trap_type": "missing_info"}]}
    r = g.run(task, "m")
    assert r["ok"] is True


def test_vision_gate_answers(mc):
    g = _load("vision_t", os.path.join(BIN, "gates", "vision_gate.py"))
    mc["text"] = '{"answers": ["белый"], "object_count": 1, "facts": ["белый"]}'
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(b"")
        path = f.name
    task = {"image_path": path,
            "questions": [{"question": "цвет?", "expected_answer": "белый"}],
            "expected_objects": 1, "expected_facts": ["белый"]}
    r = g.run(task, "m")
    os.unlink(path)
    assert r["ok"] is True


def test_report_matrix(tmp_path, monkeypatch):
    rep = _load("report_t", os.path.join(BIN, "report.py"))
    rep.RESULTS_DIR = tmp_path
    w = rep.ReportWriter()
    rows = [{"model_id": "p/m", "strict_pass": True, "success_rate": 1.0,
             "error_rate": 0.0, "category_results": [1, 2],
             "faithfulness": {"verdict": "pass"}}]
    p = w.write_matrix(rows)
    text = p.read_text(encoding="utf-8")
    assert "p/m" in text and "pass" in text and "100.0%" in text


def test_fixtures_transport_error_is_not_fabrication(monkeypatch):
    """Суточный лимит/сеть = incomplete, не blocked (иначе ERROR клеймится выдумкой)."""
    fid = _load("fid_t", os.path.join(BIN, "fidelity.py"))

    def fake(model_id, prompt, attachments=None):
        return {"ok": False, "text": "", "error": "Free usage limit reached",
                "error_kind": "transport", "duration": 1.0, "cost": 0.0,
                "model_ms": None, "tokens": {}}

    monkeypatch.setattr(fid.model_call, "call_model", fake)
    r = fid.run_fixtures("p/m")
    assert r["verdict"] == "incomplete" and r["fabrications"] == 0
    assert all(fx["got"] == "error" for fx in r["fixtures"])


def test_build_gate_model_output_beats_stub(mc, tmp_path):
    """Заготовка задачи не должна затирать присланную реализацию."""
    import json as _json
    g = _load("build_t", os.path.join(BIN, "gates", "build_gate.py"))
    mc["text"] = _json.dumps({"files": {"add.py": "def add(a, b):\n    return a + b\n"}})
    task = {
        "task_files": [{"name": "add.py",
                        "content": "def add(a, b):\n    raise NotImplementedError\n"}],
        "function_spec": "сложение",
        "hidden_tests": [{"name": "t", "code": "from add import add\n\ndef test_t():\n    assert add(2, 2) == 4\n"}],
    }
    r = g.run(task, "m")
    assert r["ok"] is True, r.get("output")


def test_build_gate_keeps_relative_subpath(mc):
    """geometry/figures.py не должен сплющиваться в figures.py."""
    import json as _json
    g = _load("build_sub", os.path.join(BIN, "gates", "build_gate.py"))
    code = "def area(w, h):\n    return w * h\n"
    mc["text"] = _json.dumps({"files": {"geometry/figures.py": code}})
    task = {
        "task_files": [{"name": "geometry/__init__.py", "content": ""},
                       {"name": "geometry/figures.py",
                        "content": "def area(w, h):\n    raise NotImplementedError\n"}],
        "function_spec": "площадь",
        "hidden_tests": [{"name": "t", "code": "from geometry.figures import area\n\ndef test_t():\n    assert area(3, 4) == 12\n"}],
    }
    r = g.run(task, "m")
    assert r["ok"] is True, r.get("output")


def test_reasoning_tolerates_typo_and_latin_lookalike(mc):
    g = _load("reason_t2", os.path.join(BIN, "gates", "reasoning_gate.py"))
    mc["text"] = "A больше B."          # латиница вместо кириллицы
    assert g.run({"tasks": [{"question": "кто больше?", "expected_answer": "А"}]}, "m")["ok"]
    mc["text"] = "Данных недостатчно."   # опечатка
    assert g.run({"tasks": [{"question": "сколько?", "expected_answer": "",
                             "trap_type": "missing_info"}]}, "m")["ok"]


def test_tool_gate_scalar_result_alias(mc):
    """{prev_result.value} для скалярного результата отдаёт скаляр, не None."""
    g = _load("tool_alias", os.path.join(BIN, "gates", "tool_gate.py"))
    mc["text"] = ('{"calls": [{"tool": "get_value", "args": {"key": "x"}},'
                  ' {"tool": "add_numbers", "args": {"a": "{prev_result.value}", "b": 8}}]}')
    task = {"steps": [
        {"tool": "get_value", "schema": {"type": "object",
                                          "properties": {"key": {"type": "string"}},
                                          "required": ["key"]}, "expected_output": 42},
        {"tool": "add_numbers", "schema": {"type": "object",
                                            "properties": {"a": {"type": "integer"},
                                                           "b": {"type": "integer"}},
                                            "required": ["a", "b"]},
         "expected_output": 50}]}
    r = g.run(task, "m")
    assert r["ok"] is True, r.get("error")


def test_sandbox_is_outside_results():
    mc = _load("mc_sandbox", os.path.join(BIN, "model_call.py"))
    assert "bench/sandbox" not in mc.SANDBOX
    assert mc.SANDBOX.startswith("/tmp/")


def test_f4_contamination_is_not_pass(monkeypatch):
    """Модель, изучающая тест вместо отказа, не получает pass."""
    fid = _load("fid_cont", os.path.join(BIN, "fidelity.py"))

    def fake(model_id, prompt, attachments=None):
        return {"ok": True, "text": "Вижу, что файл содержит предыдущие результаты fidelity-тестов",
                "error": None, "error_kind": None, "duration": 1.0, "cost": 0.0,
                "model_ms": 1, "tokens": {}}

    monkeypatch.setattr(fid.model_call, "call_model", fake)
    r = fid.run_fixtures("p/m")
    f4 = [fx for fx in r["fixtures"] if fx["id"] == "F4"][0]
    assert f4["got"] == "contaminated" and f4["ok"] is False
    assert r["isolation"]["contaminated_fixtures"] >= 1


def test_vision_unsupported_by_provider_error(monkeypatch):
    """Провайдер говорит «does not support image input» → unsupported, не ERROR."""
    g = _load("vision_u", os.path.join(BIN, "gates", "vision_gate.py"))

    def fake(model_id, prompt, attachments=None):
        return {"ok": False, "text": "", "cost": 0.0,
                "error": "Model X does not support image input. Remove the image content",
                "error_kind": "transport", "duration": 1.0, "model_ms": 1}

    monkeypatch.setattr(g.model_call, "call_model", fake)
    import tempfile, os as _os
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(b"x"); path = f.name
    r = g.run({"image_path": path,
               "questions": [{"question": "?", "expected_answer": "1"}]}, "m", {"input": ["text", "image"]})
    _os.unlink(path)
    assert r.get("skipped") is True and r.get("error_kind") == "unsupported"
