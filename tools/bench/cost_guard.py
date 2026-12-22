#!/usr/bin/env python3
"""Счётчик и ограничение бюджета для бенчмарка.

Отслеживает накопленные затраты и блокирует выполнение при превышении лимита.
"""

import json
import os
from pathlib import Path


class CostGuard:
    """Контроль бюджета сессииベンчмарка."""
    
    def __init__(self, budget: float = 100.0, session_id: str = None):
        self.budget = budget
        self.session_id = session_id or "default"
        self.spent = 0.0
        self.log_file = Path(os.path.expanduser("~/.local/state/opencode/bench/cost_log.jsonl"))
        os.makedirs(self.log_file.parent, exist_ok=True)
    
    def add_cost(self, cost: float):
        """Добавить затраты."""
        self.spent += cost
        self._log(cost)
    
    def _log(self, cost: float):
        """Записать трату в лог."""
        entry = {
            "timestamp": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ"),
            "session_id": self.session_id,
            "cost": cost,
            "total_spent": self.spent,
        }
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    
    def remaining(self) -> float:
        """Возвратить оставшийся бюджет."""
        return max(0.0, self.budget - self.spent)
    
    def exceeded(self) -> bool:
        """Проверить, превышен ли бюджет."""
        return self.spent >= self.budget
    
    def can_afford(self, cost: float) -> bool:
        """Проверить, можно ли потратить указанную сумму."""
        return (self.spent + cost) <= self.budget
    
    def get_report(self) -> dict:
        """Вернуть отчёт о бюджете."""
        return {
            "budget": self.budget,
            "spent": self.spent,
            "remaining": self.remaining(),
            "exceeded": self.exceeded(),
        }