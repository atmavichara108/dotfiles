#!/usr/bin/env python3
"""Regression tests for same-day staged edits in header-check."""
import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).with_name("header-check.py")


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        check=True,
    )


def check(repo, *args):
    return subprocess.run(
        [sys.executable, str(CHECKER), *args, "--repo", str(repo),
         "--staged", "--strict"], capture_output=True, text=True,
    )


class SameDayStagedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="header-check-test-")
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "header-check-test")
        git(self.repo, "config", "user.email", "header-check@example.invalid")
        self.path = self.repo / "04-Memory" / "sample.md"
        self.path.parent.mkdir()
        self.today = datetime.date.today().isoformat()
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {self.today}\n---\n\nbody v1\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "04-Memory/sample.md")
        git(self.repo, "commit", "-qm", "initial")

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_day_edit_passes_without_future_timestamp(self):
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {self.today}\n---\n\nbody v2\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "04-Memory/sample.md")
        result = check(self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.path.read_text(encoding="utf-8").splitlines()[2],
            f"timestamp: {self.today}",
        )

    def test_stale_header_fix_then_strict_check_passes(self):
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {yesterday}\n---\n\nbody v2\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "04-Memory/sample.md")
        self.assertEqual(check(self.repo).returncode, 1)
        fixed = subprocess.run(
            [sys.executable, str(CHECKER), "--fix", "--staged", "--repo",
             str(self.repo)], capture_output=True, text=True,
        )
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        result = check(self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"timestamp: {self.today}",
                      self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
