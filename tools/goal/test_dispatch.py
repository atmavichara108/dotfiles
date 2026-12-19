#!/usr/bin/env python3
"""Тесты goal-dispatch (stdlib unittest, фейковый OpenCode API).

Запуск: python3 -m unittest discover -s tools/goal -p 'test_*.py' -v
"""
import argparse
import fcntl
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dispatch  # noqa: E402


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


class FakeAPI:
    """Фейковый OpenCode: GET /api/session/<sid>, GET /api/project, POST .../prompt."""

    def __init__(self):
        self.sessions = {}
        self.prompts = []
        api = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path == "/api/project":
                    return self._json(200, {"data": []})
                m = re.match(r"^/api/session/([^/]+)$", self.path)
                if not m:
                    return self._json(404, {"error": "no route"})
                s = api.sessions.get(m.group(1))
                if not s:
                    return self._json(404, {"error": "not found"})
                if s.get("code"):
                    return self._json(s["code"], {"error": "fake"})
                return self._json(200, {"data": s["data"]})

            def do_POST(self):
                m = re.match(r"^/api/session/([^/]+)/prompt$", self.path)
                if not m:
                    return self._json(404, {"error": "no route"})
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                api.prompts.append((m.group(1), body.get("text", "")))
                return self._json(200, {"ok": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class DispatchBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dispatch-test-")
        self.goals = os.path.join(self.tmp, "goals")
        self.ddir = os.path.join(self.tmp, "goal-dispatch")
        self.inc = os.path.join(self.tmp, "incidents")
        os.makedirs(self.goals)
        self.api = FakeAPI()
        self.saved = (dispatch.GOALS_DIR, dispatch.DISPATCH_DIR,
                      dispatch.STATE_FILE, dispatch.JOURNAL, dispatch.LOCK_FILE,
                      dispatch.INCIDENTS_DIR, dispatch.ENDPOINT,
                      dispatch.SERVICE_JSON, dispatch._WAKE)
        svc = os.path.join(self.tmp, "service.json")
        json.dump({"password": "test"}, open(svc, "w"))
        dispatch.GOALS_DIR = self.goals
        dispatch.DISPATCH_DIR = self.ddir
        dispatch.STATE_FILE = os.path.join(self.ddir, "state.json")
        dispatch.JOURNAL = os.path.join(self.ddir, "journal.jsonl")
        dispatch.LOCK_FILE = os.path.join(self.ddir, "lock")
        dispatch.INCIDENTS_DIR = self.inc
        dispatch.ENDPOINT = f"http://127.0.0.1:{self.api.port}"
        dispatch.SERVICE_JSON = svc
        dispatch._WAKE = None

    def tearDown(self):
        self.api.close()
        (dispatch.GOALS_DIR, dispatch.DISPATCH_DIR, dispatch.STATE_FILE,
         dispatch.JOURNAL, dispatch.LOCK_FILE, dispatch.INCIDENTS_DIR,
         dispatch.ENDPOINT, dispatch.SERVICE_JSON, dispatch._WAKE) = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mk_goal(self, sid, status="active", items=None, updated=None, **extra):
        g = {"objective": "тест", "criteria": ["c"], "status": status,
             "updated_at": iso(updated if updated is not None else int(time.time())),
             "items": items if items is not None else
             [{"id": "i1", "text": "пункт", "status": "todo"}]}
        g.update(extra)
        json.dump(g, open(os.path.join(self.goals, sid + ".json"), "w"),
                  ensure_ascii=False)
        return g

    def mk_session(self, sid, busy=False):
        now = int(time.time())
        t = {"updated": now, "idle": now - 10} if busy else \
            {"updated": now - 20, "idle": now - 10}
        self.api.sessions[sid] = {"data": {"id": sid, "agent": "sysop",
                                           "projectID": "p1", "time": t}}

    def state(self):
        try:
            return json.load(open(dispatch.STATE_FILE, encoding="utf-8"))
        except Exception:
            return {}

    def run_once(self, *flags):
        rc = dispatch.main(["once", *flags])
        return rc

    def entry(self, sid):
        return self.state().get("sessions", {}).get(sid, {})


class TestTerminal(DispatchBase):
    def test_done_all_items(self):
        sid = "ses_done"
        self.mk_session(sid)
        self.mk_goal(sid, items=[{"id": "i1", "text": "a", "status": "done",
                                  "evidence": "ok"}])
        self.run_once()
        self.assertEqual(self.entry(sid)["state"], "DONE")
        self.assertEqual(self.api.prompts, [])

    def test_goal_status_done_and_dropped(self):
        self.mk_session("ses_sd")
        self.mk_goal("ses_sd", status="done")
        self.mk_session("ses_sr")
        self.mk_goal("ses_sr", status="dropped", close_reason="kill")
        self.run_once()
        self.assertEqual(self.entry("ses_sd")["state"], "DONE")
        self.assertEqual(self.entry("ses_sr")["state"], "STOPPED")
        self.assertEqual(self.api.prompts, [])

    def test_blocked_item(self):
        sid = "ses_blocked"
        self.mk_session(sid)
        self.mk_goal(sid, items=[
            {"id": "i1", "text": "a", "status": "done", "evidence": "ok"},
            {"id": "i2", "text": "b", "status": "blocked",
             "reason": "нужен владелец"}])
        self.run_once()
        e = self.entry(sid)
        self.assertEqual(e["state"], "BLOCKED")
        self.assertIn("нужен владелец", e["reason"])
        self.assertEqual(self.api.prompts, [])

    def test_stale_orphan(self):
        sid = "ses_stale"
        self.mk_session(sid)
        self.mk_goal(sid, updated=int(time.time()) - 8 * 86400)
        self.run_once()
        self.assertEqual(self.entry(sid)["state"], "ORPHAN-STALE")
        self.assertEqual(self.api.prompts, [])

    def test_orphan_404(self):
        sid = "ses_dead"
        self.mk_goal(sid)
        self.run_once()
        self.assertEqual(self.entry(sid)["state"], "ORPHAN")
        self.assertEqual(self.api.prompts, [])

    def test_paused(self):
        sid = "ses_paused"
        self.mk_session(sid)
        self.mk_goal(sid, status="paused")
        self.run_once()
        self.assertEqual(self.entry(sid)["state"], "PAUSED")
        self.assertEqual(self.api.prompts, [])


class TestResume(DispatchBase):
    def test_resume_once_then_backoff_dedup(self):
        sid = "ses_run"
        self.mk_session(sid)
        self.mk_goal(sid)
        self.run_once()
        self.assertEqual(len(self.api.prompts), 1)
        sid_sent, text = self.api.prompts[0]
        self.assertEqual(sid_sent, sid)
        self.assertIn("goal.py next", text)
        e = self.entry(sid)
        self.assertEqual(e["state"], "RETRY-PENDING")
        self.assertEqual(e["attempts"], 1)
        self.assertGreater(e["next_attempt_ts"], int(time.time()))
        # второй проход сразу — окно backoff, зова нет (дедуп)
        self.run_once()
        self.assertEqual(len(self.api.prompts), 1)
        self.assertEqual(self.entry(sid)["attempts"], 1)

    def test_busy_no_prompt(self):
        sid = "ses_busy"
        self.mk_session(sid, busy=True)
        self.mk_goal(sid)
        self.run_once()
        self.assertEqual(self.entry(sid)["state"], "BUSY")
        self.assertEqual(self.api.prompts, [])

    def test_api_error_no_crash(self):
        sid = "ses_err"
        self.api.sessions[sid] = {"code": 500}
        self.mk_goal(sid)
        self.run_once()
        e = self.entry(sid)
        self.assertEqual(e["state"], "RETRY-PENDING")
        self.assertEqual(e["failures"], 1)
        self.assertGreater(e["next_attempt_ts"], int(time.time()))
        self.assertEqual(self.api.prompts, [])

    def test_max_wakes_cap(self):
        for i in range(4):
            sid = f"ses_w{i}"
            self.mk_session(sid)
            self.mk_goal(sid)
        self.run_once("--max-wakes", "2")
        self.assertEqual(len(self.api.prompts), 2)

    def test_progress_resets_attempts(self):
        sid = "ses_prog"
        self.mk_session(sid)
        now = int(time.time())
        self.mk_goal(sid, updated=now - 5)
        os.makedirs(self.ddir, exist_ok=True)
        json.dump({"version": 1, "sessions": {sid: {
            "state": "RETRY-PENDING", "attempts": 5, "failures": 2,
            "last_prompt_ts": now - 100, "next_attempt_ts": now + 9999}}},
            open(dispatch.STATE_FILE, "w"))
        self.run_once()
        self.assertEqual(len(self.api.prompts), 1)
        self.assertEqual(self.entry(sid)["attempts"], 1)
        self.assertEqual(self.entry(sid)["failures"], 0)

    def test_budget_stopped(self):
        sid = "ses_budget"
        self.mk_session(sid)
        now = int(time.time())
        self.mk_goal(sid, updated=now - 50)
        os.makedirs(self.ddir, exist_ok=True)
        json.dump({"version": 1, "sessions": {sid: {
            "state": "RETRY-PENDING", "attempts": 24,
            "last_prompt_ts": now - 10, "next_attempt_ts": now - 1}}},
            open(dispatch.STATE_FILE, "w"))
        self.run_once("--max-attempts", "24")
        self.assertEqual(self.entry(sid)["state"], "STOPPED")
        self.assertIn("budget", self.entry(sid)["reason"])
        self.assertEqual(self.api.prompts, [])

    def test_dry_run_no_prompt_no_state(self):
        sid = "ses_dry"
        self.mk_session(sid)
        self.mk_goal(sid)
        self.run_once("--dry-run")
        self.assertEqual(self.api.prompts, [])
        self.assertFalse(os.path.exists(dispatch.STATE_FILE))

    def test_single_flight_lock(self):
        sid = "ses_lock"
        self.mk_session(sid)
        self.mk_goal(sid)
        os.makedirs(self.ddir, exist_ok=True)
        holder = open(dispatch.LOCK_FILE, "w")
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            self.run_once()
            self.assertEqual(self.api.prompts, [])
            self.assertFalse(os.path.exists(dispatch.STATE_FILE))
        finally:
            fcntl.flock(holder.fileno(), fcntl.LOCK_UN)
            holder.close()


class TestWatchdog(DispatchBase):
    def test_watchdog_no_heartbeat(self):
        self.assertEqual(dispatch.main(["watchdog"]), 1)
        self.assertEqual(dispatch.main(["watchdog"]), 1)

    def test_watchdog_fresh_and_stale(self):
        os.makedirs(self.ddir, exist_ok=True)
        json.dump({"version": 1, "sessions": {},
                   "heartbeat_ts": int(time.time())},
                  open(dispatch.STATE_FILE, "w"))
        self.assertEqual(dispatch.main(["watchdog"]), 0)
        json.dump({"version": 1, "sessions": {},
                   "heartbeat_ts": int(time.time()) - 1000},
                  open(dispatch.STATE_FILE, "w"))
        self.assertEqual(dispatch.main(["watchdog"]), 1)

    def test_incident_written(self):
        rc = dispatch.main(["incident", "--reason", "boom"])
        self.assertEqual(rc, 0)
        files = [f for f in os.listdir(self.inc) if f.startswith("goal-dispatch-")]
        self.assertEqual(len(files), 1)
        row = json.load(open(os.path.join(self.inc, files[0])))
        self.assertEqual(row["class"], "goal-dispatch-fail")
        self.assertEqual(row["reason"], "boom")

    def test_status_lists_states(self):
        sid = "ses_stat"
        self.mk_session(sid)
        self.mk_goal(sid)
        self.run_once()
        self.assertEqual(dispatch.main(["status"]), 0)


if __name__ == "__main__":
    unittest.main()
