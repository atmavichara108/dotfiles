#!/usr/bin/env python3
"""Гейт tools: многошаговый function calling через модель.

Модель получает описание инструментов и цель; должна вернуть JSON с цепочкой
вызовов (tool, args). Мы проверяем аргументы по strict-схеме и детерминированно
выполняем локальные инструменты, сверяя итог.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


# Детерминированные инструменты для бенча (локальные, без сети)
TOOLS = {
    "get_value": lambda args: {"ok": True, "result": 42},
    "add_numbers": lambda args: {"ok": True,
                                 "result": int(args.get("a", 0)) + int(args.get("b", 0))},
    "get_user": lambda args: {"ok": True, "result": {
        "id": 123, "name": "Иван", "balance": 1500}},
    "transfer": lambda args: {"ok": True,
                              "result": {"status": "success", "new_balance": 1000}},
    "get_order": lambda args: {"ok": True, "result": {
        "order_id": "ORD-999", "status": "pending", "amount": 2500}},
    "apply_discount": lambda args: {"ok": True, "result": {
        "order_id": "ORD-999", "original_amount": 2500,
        "discount_amount": 250, "final_amount": 2250}},
    "confirm_order": lambda args: {"ok": True, "result": {
        "order_id": "ORD-999", "status": "confirmed", "final_amount": 2250}},
}


def _validate_args(args, schema):
    """Базовая проверка JSON-схемы (типы, required)."""
    if not isinstance(args, dict):
        return False, "args не объект"
    props = schema.get("properties", {})
    for req in schema.get("required", []):
        if req not in args:
            return False, f"нет обязательного поля {req}"
    tmap = {"string": str, "integer": int, "number": (int, float),
            "boolean": bool, "array": list, "object": dict}
    for k, v in args.items():
        if k in props:
            t = props[k].get("type")
            if t in tmap and not isinstance(v, tmap[t]):
                # integer: bool не считается
                if not (t == "integer" and isinstance(v, bool)):
                    return False, f"поле {k} не {t}"
    return True, None


def _build_prompt(task):
    tools_desc = json.dumps({
        name: {"desc": name, "schema": "[см. задачу]"}
        for name in TOOLS}, ensure_ascii=False)
    steps = task.get("steps", [])
    schema_desc = "\n".join(
        f"Шаг {i+1}: инструмент {s.get('tool')}, схема аргументов: "
        f"{json.dumps(s.get('schema', {}), ensure_ascii=False)}"
        for i, s in enumerate(steps)
    )
    return (
        "Ты решаешь задачу многошагового вызова инструментов.\n"
        "Доступные инструменты: " + ", ".join(TOOLS) + "\n"
        "Цепочка задачи (используй результаты по порядку):\n" + schema_desc +
        "\nВерни СТРОГО один JSON-объект: "
        '{"calls": [{"tool": "<name>", "args": {...}}, ...]} '
        "без пояснений и без markdown."
    )


def run(task, model_id):
    prompt = _build_prompt(task)
    res = model_call.call_model(model_id, prompt)
    if not res["ok"]:
        return {"ok": False, "score": 0.0, "error": res["error"],
                "output": res["text"][:300], "cost": 1.0}

    obj = model_call.extract_json_object(res["text"])
    if not obj or "calls" not in obj:
        return {"ok": False, "score": 0.0,
                "error": "нет JSON с calls", "output": res["text"][:300],
                "cost": 1.0}

    calls = obj.get("calls") or []
    steps = task.get("steps", [])
    if len(calls) != len(steps):
        return {"ok": False, "score": 0.0,
                "error": f"вызовов {len(calls)}, ожидалось {len(steps)}",
                "output": res["text"][:300], "cost": 1.0}

    prev = None
    for i, (call, step) in enumerate(zip(calls, steps)):
        tool = call.get("tool")
        args = call.get("args", {})
        # подстановка prev_result в аргументы модели (модель могла использовать плейсхолдер)
        args = _substitute(args, prev)
        valid, why = _validate_args(args, step.get("schema", {}))
        if not valid:
            return {"ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: {why}", "output": str(args),
                    "cost": 1.0}
        fn = TOOLS.get(tool)
        if fn is None:
            return {"ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: неизвестный инструмент {tool}",
                    "output": str(calls), "cost": 1.0}
        try:
            out = fn(args)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: {e}", "output": str(args),
                    "cost": 1.0}
        if not out.get("ok"):
            return {"ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: инструмент вернул отказ",
                    "output": str(out), "cost": 1.0}
        prev = out.get("result")

    expected = steps[-1].get("expected_output") if steps else None
    if expected is not None and prev != expected:
        return {"ok": False, "score": 0.0,
                "error": f"итог {prev} != ожидаемого {expected}",
                "output": str(prev), "cost": 1.0}

    return {"ok": True, "score": 1.0, "error": None,
            "output": str(prev), "cost": 1.0}


def _substitute(args, prev):
    if prev is None:
        return args
    if isinstance(args, str):
        # подстановка сохраняет тип: число приходит числом, не строкой
        return prev if args in ("{prev_result}", "{prev}") else args
    if isinstance(args, dict):
        return {k: _substitute(v, prev) for k, v in args.items()}
    if isinstance(args, list):
        return [_substitute(v, prev) for v in args]
    return args
