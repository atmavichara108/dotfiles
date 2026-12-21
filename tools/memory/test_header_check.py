#!/usr/bin/env python3
"""Regression tests for same-day staged edits in header-check."""
import datetime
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


def check_dir(directory, *args):
    return subprocess.run(
        [sys.executable, str(CHECKER), *args, "--dir", str(directory)],
        capture_output=True, text=True,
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

    def baseline(self, timestamp, body):
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {timestamp}\n---\n\n{body}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "04-Memory/sample.md")
        git(self.repo, "commit", "-qm", "scenario baseline")

    def stage(self, timestamp, body):
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {timestamp}\n---\n\n{body}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "04-Memory/sample.md")

    def fix_and_assert_green(self):
        fixed = check(self.repo, "--fix")
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        result = check(self.repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        repeated = check(self.repo, "--fix")
        self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
        self.assertIn("править нечего", repeated.stdout)

    def test_new_past_entry_accepts_current_edit_date(self):
        two_days_ago = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.baseline(two_days_ago, "body v1")
        self.stage(self.today, f"body v2\n{yesterday}: new entry")
        self.assertEqual(check(self.repo).returncode, 0)
        self.fix_and_assert_green()

    def test_new_past_entry_fix_is_idempotent(self):
        two_days_ago = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.baseline(two_days_ago, "body v1")
        self.stage(two_days_ago, f"body v2\n{yesterday}: new entry")
        self.assertEqual(check(self.repo).returncode, 1)
        self.fix_and_assert_green()

    def test_unchanged_future_mention_does_not_force_future_header(self):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.baseline(self.today, f"body v1\nDeadline: {tomorrow}")
        self.stage(self.today, f"body v2\nDeadline: {tomorrow}")
        self.assertEqual(check(self.repo).returncode, 0)
        self.fix_and_assert_green()

    def test_new_future_mention_uses_edit_date(self):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.stage(self.today, f"body v2\nDeadline: {tomorrow}")
        self.assertEqual(check(self.repo).returncode, 0)
        self.fix_and_assert_green()

    def test_future_header_is_repaired(self):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.stage(tomorrow, "body v2")
        self.assertEqual(check(self.repo).returncode, 1)
        self.fix_and_assert_green()

    def test_missing_timestamp_is_added_by_fix(self):
        self.path.write_text(
            "---\ntype: Memory\n---\n\nbody v2\n", encoding="utf-8"
        )
        git(self.repo, "add", "04-Memory/sample.md")
        self.assertEqual(check(self.repo).returncode, 1)
        self.fix_and_assert_green()
        self.assertIn(f"timestamp: {self.today}",
                      self.path.read_text(encoding="utf-8"))

    def test_invalid_timestamp_date_is_replaced_not_duplicated(self):
        self.path.write_text(
            "---\ntype: Memory\ntimestamp: 2026-02-30\n---\n\nbody v2\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "04-Memory/sample.md")
        self.assertEqual(check(self.repo).returncode, 1)
        self.fix_and_assert_green()
        content = self.path.read_text(encoding="utf-8")
        self.assertEqual(content.count("timestamp:"), 1)
        self.assertIn(f"timestamp: {self.today}", content)

    def test_missing_frontmatter_is_explicit_error(self):
        self.path.write_text("body v2\n", encoding="utf-8")
        git(self.repo, "add", "04-Memory/sample.md")
        self.assertEqual(check(self.repo).returncode, 1)
        fixed = check(self.repo, "--fix")
        self.assertEqual(fixed.returncode, 1)
        self.assertIn("нет YAML frontmatter", fixed.stdout)
        self.assertEqual(check(self.repo).returncode, 1)

    def test_directory_scan_ignores_future_mention(self):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {self.today}\n---\n\n"
            f"body v2\nDeadline: {tomorrow}\n",
            encoding="utf-8",
        )
        result = check_dir(self.path.parent)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_directory_fix_updates_stale_header(self):
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {yesterday}\n---\n\n"
            f"{self.today}: new record\n",
            encoding="utf-8",
        )
        result = check_dir(self.path.parent, "--fix")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"timestamp: {self.today}", self.path.read_text(encoding="utf-8"))
        self.assertEqual(check_dir(self.path.parent).returncode, 0)

    def test_directory_fix_adds_missing_timestamp(self):
        self.path.write_text(
            "---\ntype: Memory\n---\n\nbody v2\n", encoding="utf-8"
        )
        result = check_dir(self.path.parent, "--fix")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"timestamp: {self.today}", self.path.read_text(encoding="utf-8"))

    def test_directory_fix_reports_missing_frontmatter(self):
        self.path.write_text("body v2\n", encoding="utf-8")
        result = check_dir(self.path.parent, "--fix")
        self.assertEqual(result.returncode, 1)
        self.assertIn("нет YAML frontmatter", result.stdout)

    def test_directory_fix_repairs_future_header_to_today(self):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {tomorrow}\n---\n\nbody v2\n",
            encoding="utf-8",
        )
        result = check_dir(self.path.parent, "--fix")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"timestamp: {self.today}", self.path.read_text(encoding="utf-8"))

    def test_directory_scan_explains_future_header(self):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        self.path.write_text(
            f"---\ntype: Memory\ntimestamp: {tomorrow}\n---\n\nbody v2\n",
            encoding="utf-8",
        )
        result = check_dir(self.path.parent)
        self.assertEqual(result.returncode, 1)
        self.assertIn("timestamp в будущем", result.stdout)

    def test_directory_fix_missing_timestamp_uses_today(self):
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.path.write_text(
            f"---\ntype: Memory\n---\n\n{yesterday}: old record\n",
            encoding="utf-8",
        )
        result = check_dir(self.path.parent, "--fix")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"timestamp: {yesterday}", self.path.read_text(encoding="utf-8"))
        first = self.path.read_text(encoding="utf-8")
        repeated = check_dir(self.path.parent, "--fix")
        self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
        self.assertEqual(self.path.read_text(encoding="utf-8"), first)

    def test_staged_hint_explains_missing_frontmatter(self):
        self.path.write_text("body v2\n", encoding="utf-8")
        git(self.repo, "add", "04-Memory/sample.md")
        result = check(self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertIn("автоисправление невозможно без YAML frontmatter", result.stdout)
        self.assertNotIn("header-check.py --fix --staged", result.stdout)

    def test_new_current_entry_rejects_stale_header(self):
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self.baseline(yesterday, "body v1")
        self.stage(yesterday, f"{self.today}: body v2")
        self.assertEqual(check(self.repo).returncode, 1)
        self.fix_and_assert_green()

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
