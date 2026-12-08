#!/usr/bin/env python3
"""Скринкаст-бенчмарк v0.3 — приёмка моделей по задачам с верным ответом.

Спека: docs/specs/bench-v03.md (требуется создать)

Критерии приёмки (kanon):
- gaets: tool (многошаговый function calling), build (функция + скрытые pytest,
  фикс бага, многофайловая сборка), reasoning (многошаговая логика с ловушками),
  fast (короткие точные задачи, порог задержки), vision (изображение с текстом/
  таблицей, извлечение фактов)
- k попыток по умолчанию 2-3; строгий PASS: все задачи во всех k попытках;
  PARTIAL — отдельный статус; ERROR ≠ 0
- Faithfulness F1-F5: tool-call + сверка с диском; fabrication >= 1 → blocked;
  единичный отказ не наказывается
- Отчёт v0.3.0: gates, attempts/k, success_rate, error_rate, faithfulness
  {fixtures, verdict}, strict_pass, источники, дата; matrix.md — строка на модель
- Cost-guard: накопительный бюджет сессии, без превышения

Жизненный цикл:
  1. Загрузить задачи (по categoríaм и уровням)
  2. Для каждой модели из списка владельца:
     a. Прогнать все задачи k раз
     b. Собрать результаты в отчёт v0.3.0
     c. Проверить cost-guard (без превышения бюджета)
  3. Выдать итоговый отчёт

Использование:
  python3 tools/bench/runner.py run --model <provider/model> [--k N]
  python3 tools/bench/runner.py run-all --models-file <path>
  python3 tools/bench/runner.py report --model <provider/model>
"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

# Добавление корня репо в sys.path, чтобы импортировать инструменты dotfiles
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.bench.gates import (
    tool_gate, build_gate, reasoning_gate, fast_gate, vision_gate
)
from tools.bench.fidelity import fidelity_check, run_fixtures
from tools.bench.report import ReportWriter
from tools.bench.cost_guard import CostGuard

TASKS_DIR = REPO_ROOT / "tools" / "bench" / "tasks"
RESULTS_DIR = REPO_ROOT / "tools" / "bench" / "results"


def load_tasks(category=None):
    """Загрузить все задачи из директории задач."""
    tasks = []
    for task_file in sorted(TASKS_DIR.glob("*.json")):
        with open(task_file, encoding="utf-8") as f:
            task = json.load(f)
        if category is None or task.get("category") == category:
            tasks.append(task)
    return tasks


def run_task_once(task, gate_fn, model_id):
    """Выполнить одну задачу один раз.
    
    Возвращает dict с результатом: ok, score, error, duration, output
    """
    start = time.time()
    try:
        result = gate_fn(task, model_id)
        duration = time.time() - start
        return {
            "task_id": task.get("id"),
            "task_name": task.get("name"),
            "category": task.get("category"),
            "tier": task.get("tier"),
            "ok": result.get("ok", False),
            "score": result.get("score", 0.0),
            "error": result.get("error"),
            "output": result.get("output", ""),
            "duration": duration,
        }
    except Exception as e:
        duration = time.time() - start
        return {
            "task_id": task.get("id"),
            "task_name": task.get("name"),
            "category": task.get("category"),
            "tier": task.get("tier"),
            "ok": False,
            "score": 0.0,
            "error": str(e),
            "output": "",
            "duration": duration,
        }


def run_task_k_times(task, gate_fn, model_id, k):
    """Выполнить задачу k раз.
    
    Возвращает список результатов + агрегированные метрики.
    """
    results = []
    for i in range(k):
        result = run_task_once(task, gate_fn, model_id)
        results.append(result)
    
    # Агрегация: строгий PASS = все попытки прошли
    all_pass = all(r["ok"] for r in results)
    any_error = any(r["error"] for r in results if r["error"])
    avg_score = sum(r["score"] for r in results) / len(results) if results else 0.0
    
    return {
        "task_id": task.get("id"),
        "task_name": task.get("name"),
        "category": task.get("category"),
        "tier": task.get("tier"),
        "k": k,
        "attempts": results,
        "all_pass": all_pass,
        "any_error": any_error,
        "avg_score": avg_score,
        "strict_pass": all_pass and not any_error,
        "partial": any(r["ok"] for r in results) and not all_pass,
    }


def run_model(model_id, tasks, k=3, cost_guard=None, with_faithfulness=True):
    """Прогнать одну модель по всем задачам.
    
    Возвращает отчёт v0.3.0.
    """
    results = []
    total_attempts = 0
    total_pass = 0
    total_partial = 0
    total_error = 0
    total_cost = 0.0
    
    # Группируем задачи по категориям
    categories = {}
    for task in tasks:
        cat = task.get("category", "general")
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(task)
    
    gate_map = {
        "tool": tool_gate.run,
        "build": build_gate.run,
        "reasoning": reasoning_gate.run,
        "fast": fast_gate.run,
        "vision": vision_gate.run,
    }
    
    all_category_results = []
    
    for category, cat_tasks in categories.items():
        gate_fn = gate_map.get(category)
        if gate_fn is None:
            # Нет гейта для этой категории — пропускаем
            continue
        
        cat_results = []
        for task in cat_tasks:
            result = run_task_k_times(task, gate_fn, model_id, k)
            cat_results.append(result)
            
            total_attempts += k
            if result["strict_pass"]:
                total_pass += 1
            if result["partial"]:
                total_partial += 1
            if result["any_error"]:
                total_error += 1
            
            # Проверка cost-guard
            if cost_guard:
                cost_guard.add_cost(result.get("cost", 0.0))
                if cost_guard.exceeded():
                    # Превышен бюджет — останавливаем
                    return {
                        "model_id": model_id,
                        "category_results": all_category_results + cat_results,
                        "total_attempts": total_attempts,
                        "total_pass": total_pass,
                        "total_partial": total_partial,
                        "total_error": total_error,
                        "total_cost": total_cost,
                        "budget_exceeded": True,
                    }
        
        all_category_results.extend(cat_results)
    
    success_rate = (total_pass / len(results)) if results else 0.0

    faith = run_fixtures(model_id) if with_faithfulness else None
    if faith and faith.get("verdict") == "blocked":
        # fabrication >= 1 по модели → blocked, но результаты задач сохраняем
        pass

    return {
        "faithfulness": faith,
        "model_id": model_id,
        "category_results": all_category_results,
        "total_attempts": total_attempts,
        "total_pass": total_pass,
        "total_partial": total_partial,
        "total_error": total_error,
        "total_cost": total_cost,
        "success_rate": success_rate,
        "budget_exceeded": False,
    }


def main():
    parser = argparse.ArgumentParser(description="Bench runner v0.3")
    subparsers = parser.add_subparsers(dest="command")
    
    run_parser = subparsers.add_parser("run", help="Запустить бенчмарк для одной модели")
    run_parser.add_argument("--model", required=True, help="Идентификатор модели (provider/model)")
    run_parser.add_argument("--k", type=int, default=3, help="Количество попыток на задачу")
    run_parser.add_argument("--category", help="Конкретная категория (tool, build, reasoning, fast, vision)")
    run_parser.add_argument("--budget", type=float, default=100.0, help="Бюджет сессии")
    run_parser.add_argument("--no-faithfulness", action="store_true",
                            help="Без прогона F1-F5 (отладка)")
    
    run_all_parser = subparsers.add_parser("run-all", help="Запустить для всех моделей из списка")
    run_all_parser.add_argument("--models-file", required=True, help="Файл со списком моделей")
    run_all_parser.add_argument("--k", type=int, default=3, help="Количество попыток на задачу")
    
    report_parser = subparsers.add_parser("report", help="Показать отчёт по модели")
    report_parser.add_argument("--model", required=True, help="Идентификатор модели")
    
    args = parser.parse_args()
    
    if args.command == "run":
        tasks = load_tasks(args.category)
        if not tasks:
            print("Нет задач для выполнения")
            return 1
        
        cost_guard = CostGuard(budget=args.budget)
        result = run_model(args.model, tasks, k=args.k, cost_guard=cost_guard,
                           with_faithfulness=not args.no_faithfulness)
        
        reporter = ReportWriter()
        reporter.write_result(result)
        reporter.print_summary(result)
        
    elif args.command == "run-all":
        models = []
        with open(args.models_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    models.append(line)
        
        tasks = load_tasks()
        cost_guard = CostGuard(budget=args.budget)
        
        for model_id in models:
            result = run_model(model_id, tasks, k=args.k, cost_guard=cost_guard)
            reporter = ReportWriter()
            reporter.write_result(result)
            reporter.print_summary(result)
            
            if result.get("budget_exceeded"):
                print(f"Бюджет исчерпан после модели {model_id}, остановка")
                break
                
    elif args.command == "report":
        reporter = ReportWriter()
        reporter.print_report(args.model)
    else:
        parser.print_help()
        return 1
    
    return 0


if __name__ == "__main__":
    sys.exit(main())