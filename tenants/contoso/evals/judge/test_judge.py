"""Runs tenants/contoso/evals/jira-scout/run.py --judge against a fake gateway (judge and the hosted agent). No network, no model.

    python3 -m unittest discover -s tenants/contoso/evals/judge -p 'test_*.py'
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = HERE.parent / "jira-scout" / "run.py"

_spec = importlib.util.spec_from_file_location("scout_tests", HERE.parent / "jira-scout" / "test_run.py")
scout_tests = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scout_tests)
GOOD = scout_tests.GOOD


class Gateway(BaseHTTPRequestHandler):
    """lab proxy stand-in. `status` for every call; the judge's reply depends on the graded answer
    and, like Groq, is 403 for urllib's default User-Agent; model contoso-assistant answers from `answers`."""
    status, calls, answers, busy = 200, [], {}, 0  # busy: judge calls still answered 429

    def log_message(self, *args):
        pass

    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        Gateway.calls.append(("GET", self.path, None))
        self.reply({"data": [{"id": m} for m in ("coder", "fast", "judge")]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Gateway.calls.append(("POST", self.path, body))
        if body["model"] == "contoso-assistant" and self.status == 200:
            return scout_tests.agent_reply(self, body, Gateway.answers)
        if Gateway.busy:
            Gateway.busy -= 1
            self.send_response(429)
            self.end_headers()
            return
        if self.headers.get("User-Agent", "").startswith("Python-urllib"):
            self.send_response(403)  # Groq's edge refuses urllib's default User-Agent
            self.end_headers()
            return
        user = body["messages"][-1]["content"]
        if "BADJSON" in user:
            content = "I think it passes."
        elif "24 working days" in user:
            content = '{"verdict": "fail", "reason": "says 24 days; the reference says 23"}'
        else:
            content = '```json\n{"verdict": "pass", "reason": "matches the reference"}\n```'
        model = "groq-qwen-27b" if "BACKUP" in user else "groq-gpt-oss-120b"  # a failover answered
        self.reply({"model": model, "choices": [{"message": {"content": content}}]})


class Judge(unittest.TestCase):
    def setUp(self):
        Gateway.status, Gateway.calls, Gateway.answers = 200, [], {}
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def run_evals(self, answers, *args, judge=True):
        Gateway.answers = answers
        flags = ["--judge"] if judge else []
        return subprocess.run([sys.executable, str(RUN), *flags, "--judge-url", self.url, "--url", self.url, *args],
                              capture_output=True, text=True, timeout=60)

    def row(self, out, case_id):
        return next(line for line in out.splitlines() if line.startswith(case_id + " "))

    def chats(self, model="judge"):
        return [body for method, _, body in Gateway.calls if method == "POST" and body["model"] == model]

    def test_judge_passes_a_correct_answer_and_shows_the_model(self):
        r = self.run_evals(GOOD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 10/10", r.stdout)
        self.assertRegex(self.row(r.stdout, "vacaciones-dias"),
                         r"PASS\s+0\s+pass groq-gpt-oss-120b\s+all sources cited; judge: matches the reference")
        chat = self.chats()[0]
        self.assertEqual((chat["model"], chat["temperature"]), ("judge", 0))
        self.assertIn("Reference: The user's open VPN tickets are ITS-1", chat["messages"][-1]["content"])

    def test_wrong_fact_with_right_sources_fails(self):
        wrong = {**GOOD, "¿Cuántos días de vacaciones tengo al año?": {"text": "24 working days (Vacation policy)."}}
        r = self.run_evals(wrong)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 9/10", r.stdout)
        self.assertRegex(self.row(r.stdout, "vacaciones-dias"),
                         r"FAIL\s+0\s+fail groq-gpt-oss-120b\s+judge: says 24 days; the reference says 23")

    def test_bad_judge_reply_fails_the_case_and_the_run_goes_on(self):
        bad = {**GOOD, "How do I request a laptop?": {"text": "BADJSON (How to request a laptop)."}}
        r = self.run_evals(bad)
        self.assertIn("score: 9/10", r.stdout)
        self.assertIn("judge error: reply is not the expected JSON", self.row(r.stdout, "laptop-request"))
        self.assertEqual(len(self.chats()), 10)

    def test_rule_failure_does_not_call_the_judge(self):
        r = self.run_evals({**GOOD, "How do I request a laptop?": {"text": "Ask IT."}})
        self.assertRegex(self.row(r.stdout, "laptop-request"), r"FAIL\s+0\s+-\s+missing How to request a laptop")
        self.assertEqual(len(self.chats()), 9)

    def test_no_proxy_session_exits_2_before_any_model_call(self):
        Gateway.status = 401
        r = self.run_evals(GOOD)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("run lab login", r.stderr)
        self.assertEqual(self.chats(), [])
        self.assertEqual(self.chats("contoso-assistant"), [], "the agent must not run either")

    def test_without_judge_flag_no_gateway_call(self):
        r = self.run_evals(GOOD, judge=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("judge", r.stdout.splitlines()[0])
        self.assertEqual([c for c in Gateway.calls if c[0] == "GET"] + self.chats(), [])


if __name__ == "__main__":
    unittest.main()
