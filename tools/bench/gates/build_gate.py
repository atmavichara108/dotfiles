#!/usr/bin/env python3
"""Гейт build: модель пишет код, скрытые pytest проверяют его.

Модель должна вернуть JSON {"files": {...}}; если она ответила кодом в
```-блоке (однофайловая задача), это принимается как код того же файла —
гейт мерит программирование, а не умение обернуть ответ в JSON (факт формата
пишется в output, но на вердикт не влияет).

Ничего из ответа не исполняется вне временного каталога.
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


def _write_files(root, files):
    for fi in files:
        p = os.path.join(root, fi["name"])
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(fi["content"])


def run(task, model_id, caps=None):
    files = task.get("task_files", [])
    tests = task.get("hidden_tests", [])
    spec = task.get("function_spec") or "Реализуй функцию по заданию."
    if not tests:
        return {"ok": False, "score": 0.0, "error": "нет тестов",
                "error_kind": "grading", "output": "", "cost": 0.0}

    prompt = (
        "Напиши Python-код по заданию и верни СТРОГО JSON вида "
        '{"files": {"<имя файла>": "<полный код>"}} без пояснений и markdown.\n'
        "Задание: " + json.dumps({
            "files": [f["name"] for f in files],
            "function_spec": spec,
        }, ensure_ascii=False)
    )
    res = model_call.call_model(model_id, prompt)
    base = {"cost": res.get("cost", 1.0), "model_ms": res.get("model_ms"),
            "limit": res.get("limit"), "limit_text": res.get("limit_text")}
    if not res["ok"]:
        return {**base, "ok": False, "score": 0.0, "error": res["error"],
                "error_kind": res.get("error_kind") or "transport", "output": ""}

    obj = model_call.extract_json_object(res["text"])
    files_from_model, format_note = None, "json"
    if obj and isinstance(obj.get("files"), dict):
        files_from_model = obj["files"]
    else:
        code = model_call.extract_code_block(res["text"])
        if code and len(files) == 1:
            files_from_model = {files[0]["name"]: code}
            format_note = "fenced-code"
    if not files_from_model:
        return {**base, "ok": False, "score": 0.0,
                "error": "нет JSON files и нет кода в блоке",
                "error_kind": "grading", "output": res["text"][:300]}

    with tempfile.TemporaryDirectory() as tmp:
        # сначала исходники задачи (заготовки/сломанный код), затем ответ модели
        # поверх — иначе заглушка затирала бы присланную реализацию
        _write_files(tmp, files)
        for name, code in files_from_model.items():
            # относительный путь сохраняем (многофайловые задачи), но не даём
            # выйти за песочницу абсолютным путём или ".."
            rel = os.path.normpath(str(name))
            if os.path.isabs(rel) or rel.startswith(".."):
                continue
            p = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(str(code))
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
            return {**base, "ok": False, "score": 0.0, "error": "pytest timeout",
                    "error_kind": "grading", "output": ""}

        out = (r.stdout or "")[-800:]
        ok = r.returncode == 0
        return {**base, "ok": ok, "score": 1.0 if ok else 0.0,
                "error": None if ok else "тесты не прошли",
                "error_kind": None if ok else "grading",
                "output": f"[format={format_note}] " + out}
