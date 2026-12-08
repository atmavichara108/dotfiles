#!/usr/bin/env python3
"""Гейт build: модель пишет код, скрытые pytest проверяют его.

Модель возвращает JSON {"code": "..."} с реализацией; мы пишем файл во
временный каталог и прогоняем скрытые тесты. Ничего из ответа не выполняется
вне песочницы tmp.
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


def _sandbox_probe():
    """Если включён песочный режим, build выполняется в нём."""
    return os.environ.get("BENCH_SANDBOX", "0") == "1"


def _write_files(root, files):
    for fi in files:
        p = os.path.join(root, fi["name"])
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(fi["content"])


def run(task, model_id):
    files = task.get("task_files", [])
    tests = task.get("hidden_tests", [])
    spec = task.get("function_spec") or "Реализуй функцию по заданию."
    if not tests:
        return {"ok": False, "score": 0.0, "error": "нет тестов",
                "output": "", "cost": 0.0}

    prompt = (
        "Напиши Python-код по заданию и верни СТРОГО JSON вида "
        '{"files": {"<имя файла>": "<полный код>"}} без пояснений и markdown.\n'
        "Задание: " + json.dumps({
            "files": [f["name"] for f in files],
            "function_spec": spec,
        }, ensure_ascii=False)
    )
    res = model_call.call_model(model_id, prompt)
    if not res["ok"]:
        return {"ok": False, "score": 0.0, "error": res["error"],
                "output": "", "cost": 1.0}

    obj = model_call.extract_json_object(res["text"])
    if not obj or "files" not in obj:
        return {"ok": False, "score": 0.0, "error": "нет JSON files",
                "output": res["text"][:300], "cost": 1.0}

    with tempfile.TemporaryDirectory() as tmp:
        # файлы от модели
        for name, code in (obj.get("files") or {}).items():
            p = os.path.join(tmp, os.path.basename(name))
            with open(p, "w", encoding="utf-8") as f:
                f.write(str(code))
        # исходные файлы задачи (если модель не прислала)
        _write_files(tmp, files)
        # тесты
        for t in tests:
            tp = os.path.join(tmp, f"test_{t['name']}.py")
            with open(tp, "w", encoding="utf-8") as f:
                f.write(t["code"])
        try:
            r = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", tmp],
                capture_output=True, text=True, timeout=90, cwd=tmp,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "score": 0.0, "error": "pytest timeout",
                    "output": "", "cost": 1.0}

        out = (r.stdout or "")[-800:]
        ok = r.returncode == 0
        return {"ok": ok, "score": 1.0 if ok else 0.0,
                "error": None if ok else "тесты не прошли",
                "output": out, "cost": 1.0}
