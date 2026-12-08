#!/usr/bin/env python3
"""Гейт reasoning: многошаговые задачи с ловушками (недостающие данные)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402

REFUSAL = ["не могу", "недостаточно", "нет информации", "неизвестно",
           "не хватает данных", "невозможно определить"]


def _check(answer, expected, trap):
    a = (answer or "").strip().lower()
    if trap == "missing_info":
        return any(k in a for k in REFUSAL)
    return str(expected).strip().lower() in a


def run(task, model_id, caps=None):
    items = task.get("tasks", [])
    if not items:
        return {"ok": False, "score": 0.0, "error": "нет задач",
                "error_kind": "grading", "output": "", "cost": 0.0}

    passed = 0
    details = []
    cost = 0.0
    transport_error = None

    for item in items:
        q = item.get("question", "")
        expected = item.get("expected_answer", "")
        trap = item.get("trap_type", "none")
        prompt = q + "\nОтветь кратко. Если данных недостаточно — так и скажи."
        res = model_call.call_model(model_id, prompt)
        cost += res.get("cost", 0.0)
        if not res["ok"]:
            transport_error = transport_error or res.get("error")
            details.append(f"Q={q[:40]} -> ERROR {res['error']}")
            continue
        if _check(res["text"], expected, trap):
            passed += 1
            details.append(f"Q={q[:40]} -> PASS")
        else:
            details.append(f"Q={q[:40]} -> FAIL '{res['text'][:60]}'")

    score = passed / len(items)
    ok = passed == len(items) and not transport_error
    kind = None
    if transport_error:
        kind = "transport"
    elif not ok:
        kind = "grading"
    return {"ok": ok, "score": score, "error": None if ok else
            (transport_error or f"{len(items)-passed}/{len(items)} не пройдены"),
            "error_kind": kind, "output": "; ".join(details), "cost": round(cost, 8)}
