"""Runs evals/jira-scout/run.py against a stub `opencode` on PATH. No network, no model.

    python3 -m unittest discover -s evals/jira-scout -p 'test_*.py'
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = HERE / "run.py"

# Answers by question; prints JSON events like `opencode run --format json` (1.19.5) and logs its argv.
STUB = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
spec = json.load(open(os.environ["STUB_ANSWERS"])).get(sys.argv[-1], {"text": "I don't know."})
ev = lambda t, **kw: print(json.dumps({"type": t, "timestamp": 0, "sessionID": "s", **kw}))
ev("step_start", part={"type": "step-start"})
for tool in spec.get("tools", []):  # a name, or {"tool", "state"} as OpenCode reports a call
    tool = tool if isinstance(tool, dict) else {"tool": tool, "state": {"status": "completed"}}
    ev("tool_use", part={"type": "tool", **tool})
if "error" in spec:
    ev("error", error={"name": "APIError", "data": {"message": spec["error"]}})
if "text" in spec:
    ev("text", part={"type": "text", "text": spec["text"]})
ev("step_finish", part={"type": "step-finish"})
sys.exit(spec.get("exit", 0))
"""

GOOD = {
    "What are my open VPN tickets?": {
        "text": "Your open VPN tickets: ITS-1 (In Progress), ITS-2 (To Do) and ITS-6 (In Progress).",
        "tools": ["lab-tools_searchJiraIssuesUsingJql"]},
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
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bin = root / "bin"
        self.bin.mkdir()
        (self.bin / "opencode").write_text(STUB)
        (self.bin / "opencode").chmod(0o755)
        self.answers = root / "answers.json"
        self.log = root / "calls.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def run_evals(self, answers, *args):
        self.answers.write_text(json.dumps(answers))
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
               "STUB_ANSWERS": str(self.answers), "STUB_LOG": str(self.log)}
        return subprocess.run([sys.executable, str(RUN), *args], env=env, capture_output=True, text=True, timeout=60)

    def row(self, out, case_id):
        return next(line for line in out.splitlines() if line.startswith(case_id + " "))

    def test_all_pass(self):
        r = self.run_evals(GOOD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 10/10 (min 8)", r.stdout)
        self.assertRegex(self.row(r.stdout, "vpn-mine-open"), r"\ben\s+PASS\s+1\s+all sources cited")
        self.assertIn("says it doesn't know", self.row(r.stdout, "parking-unknown"))

    def test_calls_opencode_with_agent_and_json_outside_repo(self):
        self.run_evals(GOOD)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 10)
        self.assertEqual(calls[0]["argv"], ["run", "--agent", "contoso-assistant", "--format", "json",
                                            "What are my open VPN tickets?"])
        repo = str(HERE.parents[1])
        self.assertTrue(all(not c["cwd"].startswith(repo) for c in calls), calls[0]["cwd"])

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
                            "How do I request a laptop?": {"error": "rate limited", "exit": 1},
                            "¿Cuántos días de vacaciones tengo al año?": {"text": "", "exit": 3},
                            "What is the parking policy at the Madrid office?": {"text": "No lo sé."}},
                           "--show")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 8/10", r.stdout)
        self.assertIn("error: rate limited", self.row(r.stdout, "laptop-request"))
        self.assertIn("error: exit 3", self.row(r.stdout, "vacaciones-dias"))
        self.assertIn("PASS", self.row(r.stdout, "parking-unknown"))
        self.assertIn("--- portatil-mio\nITS-8 está In Progress.", r.stdout)

    def test_show_lists_each_tool_call_with_its_result_or_error(self):
        q = "What are my open VPN tickets?"
        r = self.run_evals({q: {"text": "I don't know.", "tools": [
            {"tool": "lab-tools_searchJiraIssuesUsingJql", "state": {"status": "completed", "output": '{"issues":\n []}'}},
            {"tool": "lab-tools_getJiraIssue", "state": {"status": "error", "error": "unknown resource " + "x" * 400}}]}},
            "--only", "vpn-mine-open", "--min", "0", "--show")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--- vpn-mine-open\nI don't know.\n  tool lab-tools_searchJiraIssuesUsingJql completed: "
                      '{"issues": []}\n  tool lab-tools_getJiraIssue error: unknown resource x', r.stdout)
        self.assertNotIn("x" * 300, r.stdout)

    def test_only_and_bad_ids(self):
        r = self.run_evals(GOOD, "--only", "portatil-mio", "--min", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("score: 1/1 (min 1)", r.stdout)
        r = self.run_evals(GOOD, "--only", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown case ids: nope", r.stderr)

    def test_opencode_missing(self):
        (self.bin / "opencode").unlink()
        self.answers.write_text("{}")
        r = subprocess.run([sys.executable, str(RUN), "--opencode", str(self.bin / "opencode")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not found on PATH", r.stdout)
        self.assertIn("score: 0/10", r.stdout)


if __name__ == "__main__":
    unittest.main()
