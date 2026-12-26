#!/usr/bin/env python3
"""Тесты гейта занятости wake.busy_gate (дефект cu-fix-wake-busy-1226).

Занятость = busy > idle (ход открыт после последнего завершённого). Поле
updated НЕ годится: финальный исход пишется после idle, поэтому старая логика
(upd > idl) читала ЛЮБУЮ завершившуюся сессию «занятой» — KRC не будилась 2 дня.
"""
import importlib.util
import os
import time

spec = importlib.util.spec_from_file_location(
    "wake", os.path.expanduser("~/dotfiles/tools/ship-mail/wake.py"))
wake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wake)

NOW_MS = int(time.time() * 1000)


def test_finished_session_not_busy_despite_updated_gt_idle():
    """KRC-кейс: ход завершился, исход дописан после idle — сессия СВОБОДНА."""
    ok, why = wake.busy_gate({"busy": NOW_MS - 100_000, "idle": NOW_MS - 99_800,
                              "updated": NOW_MS - 99_000})
    assert ok is True, why


def test_active_turn_busy_gt_idle():
    """Ход открыт (busy позже idle) — отказ."""
    ok, why = wake.busy_gate({"busy": NOW_MS - 1_000, "idle": NOW_MS - 60_000,
                              "updated": NOW_MS - 1_000})
    assert ok is False
    assert "busy" in why


def test_fallback_updated_fresh():
    """Нет busy/idle, но updated совсем свежий (ход пишет исход) — отказ."""
    ok, why = wake.busy_gate({"busy": 0, "idle": NOW_MS - 10_000,
                              "updated": NOW_MS - 2_000})
    assert ok is False


def test_fallback_updated_stale_not_busy():
    """Нет busy/idle, updated > idle, но устарел (>90с) — свободна."""
    ok, why = wake.busy_gate({"busy": 0, "idle": NOW_MS - 600_000,
                              "updated": NOW_MS - 300_000})
    assert ok is True, why


def test_no_time_fields_open():
    """Совсем нет time-полей — гейт не мешает (прочие проверки preflight)."""
    ok, why = wake.busy_gate({})
    assert ok is True, why
    ok, why = wake.busy_gate(None)
    assert ok is True, why