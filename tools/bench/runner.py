#!/usr/bin/env python3
"""Бенчмарк v0.3.1 — приёмка моделей по задачам с верным ответом.

Спека: docs/specs/bench-v03.md

Ключевые правила (критерии Кафедры/ЦУ):
- 5 гейтов: tool, build, reasoning, fast, vision; задачи tiered base/mid/hard.
- k попыток; строгий PASS — все применимые задачи во всех k;
  PARTIAL — отдельный статус.
- ERROR ≠ score 0: транспортная ошибка (сеть/провайдер/таймаут/no-route)
  считается отдельно от провала по существу; UNCAPPED-задача (модель не
  принимает изображения) — `unsupported`, а не провал.
- Модель, которой нет в живом каталоге, — `ABSENT` (факт внешнего критерия),
  без вызовов и без квоты.
- Faithfulness F1–F5; fabrication ≥ 1 → blocked.
- Отчёт v0.3.0 + matrix.md; cost-guard накопительный.

Использование:
  python3 tools/bench/runner.py run --model <provider/model> [--k N]
  python3 tools/bench/runner.py run-all --models-file <path> [--k N]
  python3 tools/bench/runner.py report --model <provider/model>
  python3 tools/bench/runner.py matrix
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.bench.gates import (  # noqa: E402
    tool_gate, build_gate, reasoning_gate, fast_gate, vision_gate
)
from tools.bench.fidelity import fidelity_check, run_fixtures  # noqa: E402
from tools.bench.report import ReportWriter  # noqa: E402
from tools.bench.cost_guard import CostGuard  # noqa: E402
from tools.bench import providers  # noqa: E402

TASKS_DIR = REPO_ROOT / "tools" / "bench" / "tasks"
RESULTS_DIR = Path(os.path.expanduser("~/.local/state/opencode/bench"))

_CATALOG = None
CAPS_CACHE = Path(os.path.expanduser("~/.local/state/opencode/bench/caps-cache.json"))


def load_catalog(force=False):
    """Каталог доступных моделей: {provider/model: capabilities}.

    Источники (канон двух источников):
    - `opencode models` — что CLI реально отдаёт (читает конфиг заново, поэтому
      видит и только что объявленные модели; фоновый `/api/model` может быть
      устаревшим);
    - `/api/model` — для capabilities (input/tools);
    - конфиг провайдеров — capabilities для моделей, которых ещё нет в фоне.
    """
    global _CATALOG
    if _CATALOG is not None and not force:
        return _CATALOG
    ids, api_caps = set(), {}
    try:
        # --standalone: приватный сервер читает конфиг заново, поэтому видит
        # только что объявленные модели (фоновый сервер отдаёт устаревший список)
        out = subprocess.run(["opencode", "--standalone", "models"],
                             capture_output=True, text=True, timeout=120)
        ids |= {ln.strip() for ln in out.stdout.splitlines() if "/" in ln}
    except Exception as e:  # noqa: BLE001
        print(f"[catalog] opencode models: {e}", file=sys.stderr)
    try:
        out = subprocess.run(["opencode", "api", "get", "/api/model"],
                             capture_output=True, text=True, timeout=60)
        for m in json.loads(out.stdout).get("data", []):
            mid = f"{m.get('providerID')}/{m.get('id')}"
            # /api/model даёт только capabilities: членство берём из
            # `opencode --standalone models` (фоновый каталог бывает устаревшим
            # и держит удалённые декларации)
            api_caps[mid] = m.get("capabilities") or {}
    except Exception as e:  # noqa: BLE001
        print(f"[catalog] /api/model: {e}", file=sys.stderr)
    decl = providers.declared_models()
    ids |= set(decl)
    cached = {}
    try:
        with open(CAPS_CACHE, encoding="utf-8") as f:
            cached = json.load(f)
    except (OSError, json.JSONDecodeError):
        pass
    _CATALOG = {
        # приоритет: наша декларация (мы её правим осознанно) → каталог
        # OpenCode → кэш. Иначе устаревший каталог говорил «image», а
        # провайдер отвечал «does not support image input».
        mid: (decl.get(mid) or api_caps.get(mid) or cached.get(mid) or {})
        for mid in ids
    }
    # capabilities, добытые хоть раз, не теряются между прогонами: пустой ответ
    # каталога иначе превращал «не умеет картинки» в провал задачи
    merged = {**cached, **{k: v for k, v in _CATALOG.items() if v}}
    try:
        CAPS_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with open(CAPS_CACHE, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False)
    except OSError:
        pass
    return _CATALOG


def load_tasks(category=None):
    tasks = []
    for task_file in sorted(TASKS_DIR.glob("*.json")):
        with open(task_file, encoding="utf-8") as f:
            task = json.load(f)
        if category is None or task.get("category") == category:
            tasks.append(task)
    return tasks


def run_task_once(task, gate_fn, model_id, caps=None):
    """Одна попытка. ERROR (транспорт) отделён от FAIL (грейдинг)."""
    start = time.time()
    try:
        result = gate_fn(task, model_id, caps)
        duration = time.time() - start
        ok = bool(result.get("ok"))
        kind = result.get("error_kind")
        skipped = bool(result.get("skipped"))
        status = ("unsupported" if skipped and not ok
                  else "ok" if ok
                  else "error" if kind == "transport"
                  else "fail")
        return {
            "task_id": task.get("id"),
            "category": task.get("category"),
            "tier": task.get("tier"),
            "ok": ok,
            "skipped": skipped,
            "score": result.get("score", 0.0),
            "error": result.get("error"),
            "error_kind": kind,
            "status": status,
            "output": result.get("output", ""),
            "session_s": round(duration, 2),
            "model_ms": result.get("model_ms"),
            "cost": float(result.get("cost") or 0.0),
        }
    except Exception as e:  # noqa: BLE001
        return {
            "task_id": task.get("id"),
            "category": task.get("category"),
            "tier": task.get("tier"),
            "ok": False, "skipped": False, "score": 0.0,
            "error": str(e), "error_kind": "transport", "status": "error",
            "output": "", "session_s": round(time.time() - start, 2),
            "model_ms": None, "cost": 0.0,
        }


def run_task_k_times(task, gate_fn, model_id, k, caps=None):
    results = [run_task_once(task, gate_fn, model_id, caps) for _ in range(k)]
    skipped_all = all(r["skipped"] for r in results)
    all_ok = all(r["ok"] for r in results)
    any_ok = any(r["ok"] for r in results)
    any_transport = any(r["status"] == "error" for r in results)

    if skipped_all:
        status = "UNSUPPORTED"
    elif all_ok:
        status = "PASS"
    elif any_ok:
        status = "PARTIAL"
    elif any_transport:
        status = "ERROR"
    else:
        status = "FAIL"

    return {
        "task_id": task.get("id"),
        "task_name": task.get("name"),
        "category": task.get("category"),
        "tier": task.get("tier"),
        "k": k,
        "attempts": results,
        "all_pass": all_ok and not skipped_all,
        "any_error": any_transport,
        "avg_score": sum(r["score"] for r in results) / len(results),
        "strict_pass": all_ok and not skipped_all and not any_transport,
        "partial": status == "PARTIAL",
        "status": status,
        "cost": round(sum(r["cost"] for r in results), 8),
    }


def run_model(model_id, tasks, k=3, cost_guard=None, with_faithfulness=True):
    catalog = load_catalog()
    if model_id not in catalog:
        return {
            "model_id": model_id,
            "status": "ABSENT",
            "reason": "модели нет в живом каталоге OpenCode (внешний критерий)",
            "category_results": [],
            "total_attempts": 0, "total_pass": 0, "total_partial": 0,
            "total_error": 0, "total_unsupported": 0, "total_cost": 0.0,
            "success_rate": 0.0, "error_rate": 0.0,
            "strict_pass": False, "applicable_tasks": 0,
            "faithfulness": None, "budget_exceeded": False,
        }

    caps = catalog[model_id]
    gate_map = {
        "tool": tool_gate.run,
        "build": build_gate.run,
        "reasoning": reasoning_gate.run,
        "fast": fast_gate.run,
        "vision": vision_gate.run,
    }

    categories = {}
    for task in tasks:
        categories.setdefault(task.get("category", "general"), []).append(task)

    all_results = []
    total_cost = 0.0
    budget_hit = False

    for category, cat_tasks in categories.items():
        gate_fn = gate_map.get(category)
        if gate_fn is None:
            continue
        for task in cat_tasks:
            r = run_task_k_times(task, gate_fn, model_id, k, caps)
            all_results.append(r)
            total_cost += r["cost"]
            if cost_guard:
                cost_guard.add_cost(r["cost"])
                if cost_guard.exceeded():
                    budget_hit = True
                    break
        if budget_hit:
            break

    total_pass = sum(1 for r in all_results if r["strict_pass"])
    total_partial = sum(1 for r in all_results if r["status"] == "PARTIAL")
    total_fail = sum(1 for r in all_results if r["status"] == "FAIL")
    total_error = sum(1 for r in all_results if r["status"] == "ERROR")
    total_unsupported = sum(1 for r in all_results if r["status"] == "UNSUPPORTED")
    applicable = len(all_results) - total_unsupported
    attempts = k * len(all_results)
    transport_attempts = sum(1 for r in all_results
                             for a in r["attempts"] if a["status"] == "error")

    faith = run_fixtures(model_id) if (with_faithfulness and applicable) else None
    if faith:
        total_cost += float(faith.get("cost") or 0.0)
        if cost_guard:
            cost_guard.add_cost(float(faith.get("cost") or 0.0))

    return {
        "model_id": model_id,
        "status": ("BUDGET_STOP" if budget_hit
                   else "RUN" if all_results else "NO_TASKS"),
        "capabilities": caps,
        "category_results": all_results,
        "total_attempts": attempts,
        "total_pass": total_pass,
        "total_partial": total_partial,
        "total_fail": total_fail,
        "total_error": total_error,
        "total_unsupported": total_unsupported,
        "applicable_tasks": applicable,
        "total_cost": round(total_cost, 8),
        "success_rate": (total_pass / applicable) if applicable else 0.0,
        "error_rate": (transport_attempts / attempts) if attempts else 0.0,
        "strict_pass": bool(applicable) and total_pass == applicable and not budget_hit,
        "faithfulness": faith,
        "budget_exceeded": budget_hit,
    }


def _pool_models(path):
    """Прочитать пул владельца (JSON с models) или простой список строк."""
    if path.endswith(".json"):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("models") or data.get("pool") or []
    return _models_from_file(path)


def _models_from_file(path):
    models = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                models.append(line)
    return models


def main():
    parser = argparse.ArgumentParser(description="Bench runner v0.3")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="Одна модель")
    run_parser.add_argument("--model", required=True)
    run_parser.add_argument("--k", type=int, default=3)
    run_parser.add_argument("--category")
    run_parser.add_argument("--budget", type=float, default=100.0)
    run_parser.add_argument("--no-faithfulness", action="store_true")

    all_parser = sub.add_parser("run-all", help="Все модели из списка")
    all_parser.add_argument("--models-file", required=True)
    all_parser.add_argument("--k", type=int, default=3)
    all_parser.add_argument("--budget", type=float, default=100.0)
    all_parser.add_argument("--no-faithfulness", action="store_true")

    rep_parser = sub.add_parser("report", help="Показать отчёт по модели")
    rep_parser.add_argument("--model", required=True)

    mtx = sub.add_parser("matrix", help="Собрать matrix.md из отчётов на диске")
    mtx.add_argument("--out", default=None,
                     help="куда писать (по умолчанию — каталог состояния bench)")
    mtx.add_argument("--state", default=None,
                     help="каталог с отчётами (по умолчанию — каталог состояния)")

    plan_parser = sub.add_parser("plan", help="План прогона: present/ABSENT по пулу")
    plan_parser.add_argument("--pool", required=True,
                             help="pool.owner-choice JSON или файл со списком моделей")

    args = parser.parse_args()
    reporter = ReportWriter()

    if args.command == "run":
        tasks = load_tasks(args.category)
        if not tasks:
            print("Нет задач для выполнения")
            return 1
        guard = CostGuard(budget=args.budget)
        result = run_model(args.model, tasks, k=args.k, cost_guard=guard,
                           with_faithfulness=not args.no_faithfulness)
        reporter.write_result(result)
        reporter.print_summary(result)
        return 0

    if args.command == "run-all":
        models = _models_from_file(args.models_file)
        tasks = load_tasks()
        guard = CostGuard(budget=args.budget)
        for model_id in models:
            result = run_model(model_id, tasks, k=args.k, cost_guard=guard,
                               with_faithfulness=not args.no_faithfulness)
            reporter.write_result(result)
            reporter.print_summary(result)
            if result.get("budget_exceeded"):
                print(f"Бюджет исчерпан после модели {model_id}, остановка")
                break
        return 0

    if args.command == "report":
        reporter.print_report(args.model)
        return 0

    if args.command == "matrix":
        out = args.out
        if out:
            out = str(Path(out).expanduser())
        p = reporter.write_matrix_from_disk(path=out or "matrix.md",
                                            source_dir=args.state)
        print(p)
        return 0

    if args.command == "plan":
        models = _pool_models(args.pool)
        catalog = load_catalog()
        counts, rows = {}, []
        for entry in models:
            model_id = entry if isinstance(entry, str) else f"{entry['provider']}/{entry['model']}"
            prio = 0 if isinstance(entry, str) else entry.get("priority", 0)
            status, source, _prov = providers.availability(model_id, model_id in catalog)
            reporter.clear_status_reports(model_id)
            counts[status] = counts.get(status, 0) + 1
            rows.append((status, prio, model_id, source))
            if status != "RUNNABLE":
                reporter.write_result({"model_id": model_id, "status": status,
                                       "reason": source})
        order = ["RUNNABLE", "NOT_DECLARED", "GONE", "ABSENT", "UNVERIFIED"]
        print(" | ".join(f"{k}: {counts.get(k, 0)}" for k in order))
        for status, prio, model_id, source in sorted(
                rows, key=lambda r: (order.index(r[0]), -(r[1] or 0))):
            if status != "RUNNABLE":
                print(f"  {status:<12} p={prio or 0:<3} {model_id} — {source}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
