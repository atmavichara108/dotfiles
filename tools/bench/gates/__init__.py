#!/usr/bin/env python3
"""Гейты бенчмарка v0.3.

Каждый гейт — это отдельный модуль с функцией run(task, model_id),
возвращающей dict с ключами:
  ok: bool — задача выполнена корректно
  score: float — оценка 0.0-1.0
  error: str|None — ошибка выполнения
  output: str — текстовый вывод
  cost: float — стоимость вызова (в условных единицах)
"""

from . import tool_gate, build_gate, reasoning_gate, fast_gate, vision_gate

__all__ = ["tool_gate", "build_gate", "reasoning_gate", "fast_gate", "vision_gate"]