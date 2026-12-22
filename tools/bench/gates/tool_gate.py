#!/usr/bin/env python3
"""Гейт tools: многошаговый function calling через модель.

Модель получает описание инструментов и цель; должна вернуть JSON с цепочкой
вызовов (tool, args). Аргументы проверяются по strict-схеме, локальные
инструменты выполняются детерминированно, итог сверяется.

Плейсхолдеры: `{prev_result}` — результат предыдущего шага целиком,
`{prev_result.field}` / `{prev_result.a.b}` — вложенное поле.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


# Детерминированные инструменты для бенча (локальные, без сети).
# Состояние сбрасывается в начале каждого прогона: баланс меняется переводом,
# иначе третий шаг tools_mid (get_user после transfer) противоречил бы второму.
_STATE = {"balance": 1500}

TOOLS = {
    "get_value": lambda args: {"ok": True, "result": 42},
    "add_numbers": lambda args: {"ok": True,
                                 "result": int(args.get("a", 0)) + int(args.get("b", 0))},
    "get_user": lambda args: {"ok": True, "result": {
        "id": 123, "name": "Иван", "balance": _STATE["balance"]}},
    "transfer": lambda args: _transfer(args),
    "get_order": lambda args: {"ok": True, "result": {
        "order_id": "ORD-999", "status": "pending", "amount": 2500}},
    "apply_discount": lambda args: _discount(args),
    "confirm_order": lambda args: {"ok": True, "result": {
        "order_id": "ORD-999", "status": "confirmed", "final_amount": 2250}},
}

DESCRIPTIONS = {
    "get_value": "get_value(key: string) -> {result: 42} — получить значение по ключу",
    "add_numbers": "add_numbers(a: integer, b: integer) -> {result: a+b} — сложить два числа",
    "get_user": "get_user(user_id: integer) -> {id, name, balance} — данные пользователя",
    "transfer": "transfer(from: integer, to: integer, amount: integer) -> {status, new_balance}",
    "get_order": "get_order(order_id: string) -> {order_id, status, amount}",
    "apply_discount": "apply_discount(order_id: string) -> {original_amount, discount_amount, final_amount}",
    "confirm_order": "confirm_order(order_id: string) -> {status, final_amount}",
}


def _discount(args):
    original = 2500
    pct = float(args.get("discount_percent") or 0)
    cut = int(round(original * pct / 100.0))
    return {"ok": True, "result": {"order_id": "ORD-999", "original_amount": original,
                                   "discount_amount": cut,
                                   "final_amount": original - cut}}


def _transfer(args):
    _STATE["balance"] = max(0, _STATE["balance"] - int(args.get("amount", 0)))
    return {"ok": True, "result": {"status": "success", "from": args.get("from"),
                                   "new_balance": _STATE["balance"]}}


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
                if not (t == "integer" and isinstance(v, bool)):
                    return False, f"поле {k} не {t}"
    return True, None


def _build_prompt(task):
    steps = task.get("steps", [])
    schema_desc = "\n".join(
        f"Шаг {i+1}: инструмент {s.get('tool')}, схема аргументов: "
        f"{json.dumps(s.get('schema', {}), ensure_ascii=False)}"
        for i, s in enumerate(steps)
    )
    tool_desc = "\n".join(DESCRIPTIONS.get(n, n) for n in TOOLS)
    goal = task.get("goal") or task.get("name") or ""
    return (
        "Ты решаешь задачу многошагового вызова инструментов.\n"
        "Доступные инструменты:\n" + tool_desc + "\n"
        "Задача: " + goal + "\n"
        "Число вызовов и их порядок: " + str(len(steps)) + ".\n"
        "Схемы аргументов по шагам (результат шага подставляется в плейсхолдер "
        "`{prev_result}` или `{prev_result.поле}`):\n" + schema_desc +
        "\nВерни СТРОГО один JSON-объект: "
        '{"calls": [{"tool": "<name>", "args": {...}}, ...]} '
        "без пояснений и без markdown."
    )


def run(task, model_id, caps=None):
    _STATE["balance"] = 1500
    prompt = _build_prompt(task)
    res = model_call.call_model(model_id, prompt)
    base = {"cost": res.get("cost", 1.0), "model_ms": res.get("model_ms"),
            "limit": res.get("limit"), "limit_text": res.get("limit_text")}
    if not res["ok"]:
        return {**base, "ok": False, "score": 0.0, "error": res["error"],
                "error_kind": res.get("error_kind") or "transport",
                "output": res["text"][:300]}

    obj = model_call.extract_json_object(res["text"])
    if not obj or "calls" not in obj:
        return {**base, "ok": False, "score": 0.0,
                "error": "нет JSON с calls", "error_kind": "grading",
                "output": res["text"][:300]}

    calls = obj.get("calls") or []
    steps = task.get("steps", [])
    if len(calls) != len(steps):
        return {**base, "ok": False, "score": 0.0,
                "error": f"вызовов {len(calls)}, ожидалось {len(steps)}",
                "error_kind": "grading", "output": res["text"][:300]}

    prev = None
    for i, (call, step) in enumerate(zip(calls, steps)):
        tool = call.get("tool")
        args = call.get("args", {})
        args = _substitute(args, prev)
        valid, why = _validate_args(args, step.get("schema", {}))
        if not valid:
            return {**base, "ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: {why}", "error_kind": "grading",
                    "output": str(args)}
        fn = TOOLS.get(tool)
        if fn is None:
            return {**base, "ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: неизвестный инструмент {tool}",
                    "error_kind": "grading", "output": str(calls)[:300]}
        try:
            out = fn(args)
        except Exception as e:  # noqa: BLE001
            return {**base, "ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: {e}", "error_kind": "grading",
                    "output": str(args)}
        if not out.get("ok"):
            return {**base, "ok": False, "score": 0.0,
                    "error": f"шаг {i+1}: инструмент вернул отказ",
                    "error_kind": "grading", "output": str(out)}
        prev = out.get("result")

    expected = steps[-1].get("expected_output") if steps else None
    if expected is not None and prev != expected:
        return {**base, "ok": False, "score": 0.0,
                "error": f"итог {prev} != ожидаемого {expected}",
                "error_kind": "grading", "output": str(prev)}

    return {**base, "ok": True, "score": 1.0, "error": None,
            "error_kind": None, "output": str(prev)}


_SCALAR_ROLES = {"result", "value", "data"}


def _lookup(prev, path):
    """Достать значение по пути 'a.b.c' из prev.

    Скалярный результат не имеет полей, но модели естественно пишут
    `{prev_result.result}` / `{prev_result.value}` (по описанию инструмента) —
    такие «роли» отдают сам скаляр, а не None.
    """
    if not isinstance(prev, (dict, list)) and all(
            part in _SCALAR_ROLES for part in path.split(".")):
        return prev
    cur = prev
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


_PLACEHOLDER = __import__("re").compile(r"^\{(?:prev|prev_result)(?:\.([A-Za-z0-9_.]+))?\}$")


def _substitute(args, prev):
    if prev is None:
        return args
    if isinstance(args, str):
        m = _PLACEHOLDER.match(args.strip())
        if not m:
            return args
        path = m.group(1)
        # подстановка сохраняет тип: число приходит числом, не строкой
        return prev if path is None else _lookup(prev, path)
    if isinstance(args, dict):
        return {k: _substitute(v, prev) for k, v in args.items()}
    if isinstance(args, list):
        return [_substitute(v, prev) for v in args]
    return args
