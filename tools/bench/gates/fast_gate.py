#!/usr/bin/env python3
"""Гейт fast: короткие точные задачи с порогом задержки."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


def run(task, model_id):
    question = task.get("question", "")
    expected = str(task.get("expected_answer", "")).strip()
    max_ms = task.get("max_latency_ms", 5000)

    prompt = (question + "\nОтветь СТРОГО ответом, без пояснений и без markdown.")
    res = model_call.call_model(model_id, prompt)
    if not res["ok"]:
        return {"ok": False, "score": 0.0, "error": res["error"],
                "output": "", "cost": 0.1}

    answer = (res["text"] or "").strip().strip(".")
    latency_ms = res["duration"] * 1000
    correct = answer.lower() == expected.lower()
    within = latency_ms <= max_ms
    ok = correct and within

    err = None
    if not correct:
        err = f"ответ '{answer}' != '{expected}'"
    if not within:
        err = (err + "; " if err else "") + f"задержка {latency_ms:.0f}мс > {max_ms}мс"

    return {"ok": ok, "score": 1.0 if ok else 0.0, "error": err,
            "output": f"ans={answer} dur={latency_ms:.0f}ms", "cost": 0.1}
