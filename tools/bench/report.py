#!/usr/bin/env python3
"""Отчёт 벤чмарка v0.3.

Формат вывода:
- JSON в ~/.local/state/opencode/bench/<model>/<timestamp>.json
- Текстовое резюме в stdout
"""

import json
import os
import time
from pathlib import Path

RESULTS_DIR = Path(os.path.expanduser("~/.local/state/opencode/bench"))


class ReportWriter:
    """Писатель отчётовベンчмарка."""
    
    def __init__(self):
        self.results_dir = RESULTS_DIR
        os.makedirs(self.results_dir, exist_ok=True)
    
    def write_result(self, result):
        """Записать результат в JSON-файл."""
        model_id = result.get("model_id", "unknown")
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        
        model_dir = self.results_dir / model_id.replace("/", "_")
        os.makedirs(model_dir, exist_ok=True)
        
        report_file = model_dir / f"{timestamp}.json"
        
        report = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "model_id": model_id,
            "total_attempts": result.get("total_attempts", 0),
            "total_pass": result.get("total_pass", 0),
            "total_partial": result.get("total_partial", 0),
            "total_error": result.get("total_error", 0),
            "success_rate": result.get("success_rate", 0.0),
            "error_rate": (result.get("total_error", 0) / max(1, len(result.get("category_results", [])))),
            "strict_pass": all(t.get("strict_pass") for t in result.get("category_results", [])),
            "faithfulness": result.get("faithfulness"),
            "total_cost": result.get("total_cost", 0.0),
            "budget_exceeded": result.get("budget_exceeded", False),
            "category_results": result.get("category_results", []),
        }
        
        with open(report_file, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        
        return report_file
    
    def print_summary(self, result):
        """Распечатать краткое резюме в stdout."""
        model_id = result.get("model_id", "unknown")
        print(f"\n{'='*60}")
        print(f"Отчёт 벤чмарка v0.3: {model_id}")
        print(f"{'='*60}")
        print(f"Всего попыток: {result.get('total_attempts', 0)}")
        print(f"Успешных: {result.get('total_pass', 0)}")
        print(f"Частичных: {result.get('total_partial', 0)}")
        print(f"Ошибок: {result.get('total_error', 0)}")
        print(f"Успешность: {result.get('success_rate', 0.0):.1%}")
        print(f"Стоимость: {result.get('total_cost', 0.0):.2f}")
        if result.get("budget_exceeded"):
            print("БЮДЖЕТ ИСЧЕРПАН")
        print(f"{'='*60}\n")
    
    def print_report(self, model_id):
        """Печатать полный отчёт по модели."""
        model_dir = self.results_dir / model_id.replace("/", "_")
        
        reports = []
        if model_dir.exists():
            for f in sorted(model_dir.glob("*.json")):
                with open(f, encoding="utf-8") as fh:
                    reports.append(json.load(fh))
        
        if not reports:
            print(f"Нет отчётов для модели {model_id}")
            return
        
        # Берем последний отчёт
        latest = reports[-1]
        print(f"\n{'='*60}")
        print(f"Отчёт 벤чмарка v0.3: {model_id}")
        print(f"Время: {latest.get('timestamp', 'неизвестно')}")
        print(f"{'='*60}")
        print(f"Всего попыток: {latest.get('total_attempts', 0)}")
        print(f"Успешных: {latest.get('total_pass', 0)}")
        print(f"Частичных: {latest.get('total_partial', 0)}")
        print(f"Ошибок: {latest.get('total_error', 0)}")
        print(f"Успешность: {latest.get('success_rate', 0.0):.1%}")
        print(f"Стоимость: {latest.get('total_cost', 0.0):.2f}")
        
        if latest.get("budget_exceeded"):
            print("БЮДЖЕТ ИСЧЕРПАН")
        
        print("\nДетали по категориям:")
        for cat_result in latest.get("category_results", []):
            print(f"  {cat_result.get('category', 'неизвестно')}:")
            print(f"    Задач: {len(cat_result.get('attempts', []))}")
            print(f"    Успешных: {sum(1 for a in cat_result.get('attempts', []) if a.get('all_pass'))}")
        
        print(f"{'='*60}\n")

    def write_matrix(self, rows, path="matrix.md"):
        """matrix.md: строка на модель (gates, k, success_rate, error_rate,
        faithfulness, strict_pass)."""
        lines = [
            "# Матрица бенчей v0.3",
            "",
            "| модель | задач | strict_pass | success_rate | error_rate | faithfulness |",
            "|---|---|---|---|---|---|",
        ]
        for r in rows:
            f = r.get("faithfulness") or {}
            fv = f.get("verdict", "n/a")
            lines.append(
                f"| {r.get('model_id')} | {len(r.get('category_results', []))} | "
                f"{r.get('strict_pass')} | {r.get('success_rate', 0.0):.1%} | "
                f"{r.get('error_rate', 0.0):.1%} | {fv} |")
        p = self.results_dir / path
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return p
