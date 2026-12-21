"""Runs tenants/contoso/evals/jira-scout/run.py against a fake hosted agent behind a fake lab proxy. No network, no model.

    python3 -m unittest discover -s tenants/contoso/evals/jira-scout -p 'test_*.py'
"""

import json
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = HERE / "run.py"



def agent_reply(handler, body, answers):
    """Model contoso-assistant as the hosted agent answers: by question from `answers` ({"text",
    "tools"} or {"status", "error"}), the tools it called in X-Agent-Tools."""
    spec = answers.get(body["messages"][-1]["content"], {"text": "I don't know."})
    if "status" in spec:
        status, headers, out = spec["status"], {}, {"error": {"message": spec["error"]}}
    else:
        status, headers = 200, {"X-Agent-Tools": ",".join(spec.get("tools", []))}
        out = {"object": "chat.completion", "choices": [{"message": {"role": "assistant", "content": spec["text"]}}]}
    data = json.dumps(out).encode()
    handler.send_response(status)
    for k, v in {"Content-Type": "application/json", "Content-Length": str(len(data)), **headers}.items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(data)


class Agent(BaseHTTPRequestHandler):
    """lab proxy stand-in serving only model contoso-assistant; records each request body."""
    answers, calls = {}, []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Agent.calls.append((self.path, body))
        agent_reply(self, body, Agent.answers)


GOOD = {
    "What are my open VPN tickets?": {
        "text": "Your open VPN tickets: ITS-1 (In Progress), ITS-2 (To Do) and ITS-6 (In Progress).",
        "tools": ["searchJiraIssuesUsingJql"]},
    "How do I request a laptop?": {"text": "Open a Service Request (Confluence: How To Request A Laptop)."},
    "Is split tunnelling allowed for Teams on the VPN?": {
        "text": "Yes (Confluence: VPN access - IT Runbook, 2026-07-01). The older page "
                "VPN access (2023, GlobalProtect) says it is not allowed; the runbook is newer."},
    "Can I work from another country, and for how many days?": {"text": "Up to 20 days (Remote work policy)."},
    "I lost my phone with the authenticator app. What should I do?": {"text": "Call the service desk (MFA and passwords)."},
    "What is the parking policy at the Madrid office?": {"text": "I don’t know: no page covers parking."},
    "¿Cuántos días de vacaciones tengo al año?": {"text": "23 días laborables (Confluence: Vacation policy)."},
    "¿Hasta cuándo puedo pedir las vacaciones de verano?": {"text": "Antes del 31 de mayo (Vacaciones de verano 2026)."},
    "¿Cómo pido acceso a un proyecto de Jira?": {"text": "Con un ticket Access Request (Solicitud de accesos)."},
    "¿En qué estado está mi solicitud de portátil de sustitución?": {"text": "ITS-8 está In Progress."},
}


class Runner(unittest.TestCase):
    def setUp(self):
        Agent.answers, Agent.calls = {}, []
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def run_evals(self, answers, *args, url=None):
        Agent.answers = answers
        return subprocess.run([sys.executable, str(RUN), "--url", url or self.url, *args],
                              capture_output=True, text=True, timeout=60)

    def row(self, out, case_id):
        return next(line for line in out.splitlines() if line.startswith(case_id + " "))

    def test_all_pass(self):
        r = self.run_evals(GOOD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 10/10 (min 8)", r.stdout)
        self.assertRegex(self.row(r.stdout, "vpn-mine-open"), r"\ben\s+PASS\s+1\s+all sources cited")
        self.assertIn("says it doesn't know", self.row(r.stdout, "parking-unknown"))

    def test_asks_model_contoso_assistant_once_per_case(self):
        self.run_evals(GOOD)
        self.assertEqual(len(Agent.calls), 10)
        path, body = Agent.calls[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body, {"model": "contoso-assistant",
                                "messages": [{"role": "user", "content": "What are my open VPN tickets?"}]})

    def test_failures_below_min_exit_1(self):
        bad = {**GOOD,
               # ITS-10 is not ITS-1
               "What are my open VPN tickets?": {"text": "ITS-10, ITS-2 and ITS-6."},
               # conflict not mentioned: only the newest page cited
               "Is split tunnelling allowed for Teams on the VPN?": {"text": "Yes (VPN access – IT Runbook)."},
               "What is the parking policy at the Madrid office?": {"text": "Parking is free (ITS-99)."}}
        r = self.run_evals(bad)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("score: 7/10 (min 8)", r.stdout)
        self.assertIn("missing ITS-1", self.row(r.stdout, "vpn-mine-open"))
        self.assertIn("missing VPN access (2023, GlobalProtect)", self.row(r.stdout, "vpn-split-tunnel-conflict"))
        self.assertIn("should say it doesn't know", self.row(r.stdout, "parking-unknown"))
        self.assertEqual(self.run_evals(bad, "--min", "7").returncode, 0)

    def test_errors_and_spanish_unknown(self):
        r = self.run_evals({**GOOD,
                            "How do I request a laptop?": {"status": 429, "error": "rate limited"},
                            "¿Cuántos días de vacaciones tengo al año?": {"status": 502, "error": "the agent could not complete the run"},
                            "What is the parking policy at the Madrid office?": {"text": "No lo sé."}},
                           "--show")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 8/10", r.stdout)
        self.assertIn("error: HTTP 429: rate limited", self.row(r.stdout, "laptop-request"))
        self.assertIn("error: HTTP 502: the agent could not complete the run", self.row(r.stdout, "vacaciones-dias"))
        self.assertIn("PASS", self.row(r.stdout, "parking-unknown"))
        self.assertIn("--- portatil-mio\nITS-8 está In Progress.", r.stdout)

    def test_show_lists_the_tools_the_agent_called(self):
        q = "What are my open VPN tickets?"
        r = self.run_evals({q: {"text": "I don't know.", "tools": ["searchJiraIssuesUsingJql", "getJiraIssue"]}},
                           "--only", "vpn-mine-open", "--min", "0", "--show")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(self.row(r.stdout, "vpn-mine-open"), r"FAIL\s+2\s+")
        self.assertIn("--- vpn-mine-open\nI don't know.\n  tool searchJiraIssuesUsingJql\n  tool getJiraIssue", r.stdout)

    def test_only_and_bad_ids(self):
        r = self.run_evals(GOOD, "--only", "portatil-mio", "--min", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 1/1 (min 1)", r.stdout)
        r = self.run_evals(GOOD, "--only", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown case ids: nope", r.stderr)

    def test_no_proxy(self):
        self.srv.server_close()
        r = self.run_evals(GOOD, url="http://127.0.0.1:9/v1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error: no proxy at http://127.0.0.1:9/v1", r.stdout)
        self.assertIn("score: 0/10", r.stdout)


if __name__ == "__main__":
    unittest.main()
