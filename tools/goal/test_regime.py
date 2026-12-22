#!/usr/bin/env python3
"""Тесты реестра режимов goal.py (заявка ЦУ cu-ic-goal-regime-1217, канон 17.12).

Негатив: lift без --notified или с пустым списком — отказ (rc≠0), запись не
меняется; verify ловит снятие без уведомлённых. Продуктив: add → list → lift →
verify PASS. Изолированный GOAL_STATE_DIR.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GOAL = os.path.join(HERE, "goal.py")


def run(*args, state_dir):
    env = dict(os.environ, GOAL_STATE_DIR=state_dir)
    return subprocess.run([sys.executable, GOAL, *args], capture_output=True,
                          text=True, env=env)


class RegimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="regime-test-")
        self.state = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_lift_without_notified_rc_nonzero(self):
        r = run("regime", "add", "fr1", "--source", "слово владельца 17.12",
                "--boundaries", "push", state_dir=self.state)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("regime", "lift", "fr1", "--source", "снято",
                state_dir=self.state)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("не принимается", r.stderr)
        d = json.load(open(os.path.join(self.state, "regimes.json")))
        self.assertIsNone(d["regimes"]["fr1"]["lifted"])

    def test_lift_empty_notified_rc_nonzero(self):
        run("regime", "add", "fr2", "--source", "s", state_dir=self.state)
        r = run("regime", "lift", "fr2", "--source", "s", "--notified", "",
                state_dir=self.state)
        self.assertNotEqual(r.returncode, 0)

    def test_add_then_lift_then_list_and_verify(self):
        r = run("regime", "add", "fr3", "--source", "источник",
                "--boundaries", "b1", "--notify", "ses_a", state_dir=self.state)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("regime", "lift", "fr3", "--source", "источник-снятия",
                "--notified", "ses_a,ses_b", state_dir=self.state)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("regime", "list", state_dir=self.state)
        self.assertIn("СНЯТ", r.stdout)
        self.assertIn("ses_a", r.stdout)
        r = run("regime", "verify", state_dir=self.state)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_verify_detects_lifted_without_notified(self):
        run("regime", "add", "fr4", "--source", "s", state_dir=self.state)
        p = os.path.join(self.state, "regimes.json")
        d = json.load(open(p))
        d["regimes"]["fr4"]["lifted"] = "2026-12-19T00:00:00Z"
        d["regimes"]["fr4"]["lift_source"] = "s"
        d["regimes"]["fr4"]["lift_notified"] = []
        json.dump(d, open(p, "w"))
        r = run("regime", "verify", state_dir=self.state)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("REGIME-VERIFY FAIL", r.stdout)

    def test_add_requires_source(self):
        r = run("regime", "add", "fr5", state_dir=self.state)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
