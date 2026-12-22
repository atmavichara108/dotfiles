#!/usr/bin/env python3
"""Гейт fast: короткие точные задачи с порогом задержки.

Задержка берётся из окна событий модели (`model_ms`), а не из wall-времени
процесса: `opencode run` тратит 2–3 с на старт, и порог, считавший его,
мерил node, а не модель.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


def run(task, model_id, caps=None):
    question = task.get("question", "")
    expected = str(task.get("expected_answer", "")).strip()
    max_ms = task.get("max_latency_ms", 5000)

    prompt = (question + "\nОтветь СТРОГО ответом, без пояснений и без markdown.")
    res = model_call.call_model(model_id, prompt)
    base = {"cost": res.get("cost", 0.1), "model_ms": res.get("model_ms"),
            "startup_ms": res.get("startup_ms"), "duration": res.get("duration"),
            "limit": res.get("limit"), "limit_text": res.get("limit_text")}
    if not res["ok"]:
        return {**base, "ok": False, "score": 0.0, "error": res["error"],
                "error_kind": res.get("error_kind") or "transport", "output": ""}

    answer = (res["text"] or "").strip().strip(".")
    latency_ms = res.get("model_ms") or (res["duration"] * 1000)
    correct = answer.lower() == expected.lower()
    within = latency_ms <= max_ms
    ok = correct and within

    err, kind = None, None
    if not correct:
        err = f"ответ '{answer}' != '{expected}'"
        kind = "grading"
    if not within:
        err = (err + "; " if err else "") + f"задержка {latency_ms:.0f}мс > {max_ms}мс"
        kind = "grading"

    return {**base, "ok": ok, "score": 1.0 if ok else 0.0, "error": err,
            "error_kind": kind,
            "output": (f"ans={answer} model_ms={latency_ms:.0f} "
                       f"startup_ms={res.get('startup_ms')}")}
