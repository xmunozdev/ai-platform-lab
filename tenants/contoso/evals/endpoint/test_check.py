"""Runs tenants/contoso/evals/endpoint/check.py against a stub realm and a stub eval endpoint. No network, no model.

    python3 -m unittest discover -s tenants/contoso/evals/endpoint -p 'test_*.py'
"""

import base64
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE / "check.py"
sys.path.insert(0, str(HERE))
import check  # noqa: E402

EMPLOYEE = ["searchJiraIssuesUsingJql", "searchConfluence", "get_my_absences", "web_search", "web_fetch"]
HR = EMPLOYEE + ["get_team_absences", "get_salary_bands"]


def jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


class Stub(http.server.BaseHTTPRequestHandler):
    """Realm token endpoint and eval endpoint: models, MCP tools/list and tools/call by caller."""
    lists = {"eval-ci-employee": EMPLOYEE, "eval-ci-hr": HR}
    takes = {"searchJiraIssuesUsingJql": ["jql", "fields"], "searchConfluence": ["cql"], "web_search": ["renamed"]}  # the first is required by the server
    failing = set()  # tool names whose call returns isError

    def reply(self, code, body, sse=False):
        data = (f"event: message\ndata: {json.dumps(body)}\n\n" if sse else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("content-type", "text/event-stream" if sse else "application/json")
        self.send_header("content-length", str(len(data)))
        if sse:
            self.send_header("mcp-session-id", "s1")
        self.end_headers()
        self.wfile.write(data)

    def caller(self):
        token = self.headers.get("authorization", "").removeprefix("Bearer ").split(".")[1]
        return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))["azp"]

    def do_GET(self):  # noqa: N802
        self.reply(200, {"data": [{"id": "coder"}, {"id": "judge"}]})

    def do_POST(self):  # noqa: N802
        raw = self.rfile.read(int(self.headers["content-length"])).decode()
        if self.path.endswith("/token"):
            form = dict(p.split("=", 1) for p in raw.split("&"))
            if form.get("client_secret") != "s3cret":
                return self.reply(401, {"error": "unauthorized_client"})
            return self.reply(200, {"access_token": jwt({"azp": form["client_id"]}), "expires_in": 300})
        msg = json.loads(raw)
        if "id" not in msg:
            return self.reply(202, {})
        result = {}
        if msg["method"] == "tools/list":
            result = {"tools": [{"name": n, "inputSchema": {"properties": dict.fromkeys(self.takes.get(n, []), {}), "required": self.takes.get(n, [])[:1]}}
                                for n in self.lists[self.caller()]]}
        elif msg["method"] == "tools/call":
            name = msg["params"]["name"]
            result = {"content": [{"type": "text", "text": f"{name} rows"}], "isError": name in self.failing}
        self.reply(200, {"jsonrpc": "2.0", "id": msg["id"], "result": result}, sse=True)

    def log_message(self, *a):
        pass


class Check(unittest.TestCase):
    def setUp(self):
        Stub.lists, Stub.failing = {"eval-ci-employee": EMPLOYEE, "eval-ci-hr": HR}, set()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def run_check(self, **secrets):
        env = {k: v for k, v in os.environ.items() if not k.startswith("EVAL_")}
        env.update({"EVAL_EMPLOYEE_SECRET": "s3cret", "EVAL_HR_SECRET": "s3cret", **secrets})
        return subprocess.run([sys.executable, str(CHECK), "--issuer", f"{self.url}/realms/contoso",
                               "--eval-url", f"{self.url}/eval"], env=env, capture_output=True, text=True, timeout=60)

    def test_both_identities_reach_models_and_every_target(self):
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok   eval-ci-employee: GET /v1/models → 200, coder, judge", r.stdout)
        self.assertIn("ok   eval-ci-hr: tools/list 7 tool(s)", r.stdout)
        for target, (tool, _) in check.PROBES.items():
            self.assertIn(f"ok   eval-ci-hr: {target}: {tool} ok: {tool} rows", r.stdout)

    def test_a_saas_parameter_the_catalog_has_wrong_fails(self):
        self.addCleanup(setattr, Stub, "takes", Stub.takes)
        Stub.takes = {**Stub.takes, "searchConfluence": ["query", "limit"]}
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("but searchConfluence takes limit, query (required: query)", r.stdout)
        self.assertNotIn("searchJiraIssuesUsingJql takes", r.stdout)  # the control: an optional one it has more than the catalog

    def test_a_tool_the_roles_dont_allow_fails(self):
        Stub.lists["eval-ci-employee"] = EMPLOYEE + ["get_salary_bands"]
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("FAIL eval-ci-employee: tools/list 6 tool(s), not allowed: get_salary_bands", r.stdout)
        self.assertIn("ok   eval-ci-hr: tools/list 7 tool(s)", r.stdout)  # the control

    def test_a_target_without_tools_or_with_a_failing_call_fails(self):
        Stub.lists["eval-ci-employee"] = [n for n in EMPLOYEE if n not in ("web_search", "web_fetch")]
        Stub.failing = {"searchConfluence"}
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("FAIL eval-ci-employee: web-search: no tool listed", r.stdout)
        self.assertIn("FAIL eval-ci-hr: atlassian: searchConfluence error", r.stdout)
        self.assertIn("ok   eval-ci-hr: contoso-hr: get_my_absences ok", r.stdout)

    def test_bad_or_missing_secret(self):
        r = self.run_check(EVAL_HR_SECRET="wrong-secret-value")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL eval-ci-hr: token refused", r.stdout)
        self.assertNotIn("wrong-secret-value", r.stdout + r.stderr)
        r = self.run_check(EVAL_HR_SECRET="")
        self.assertEqual(r.returncode, 2)
        self.assertIn("EVAL_HR_SECRET not set", r.stderr)

    def test_every_catalog_target_has_a_probe_tool_it_lists(self):
        tools = check.catalog()
        for target in {t for t, _ in tools.values()} - check.SKIPPED:
            self.assertIn(target, check.PROBES)
            self.assertEqual(tools[check.PROBES[target][0]][0], target)
        self.assertEqual(check.roles("hr"), {"employee", "hr"})


if __name__ == "__main__":
    unittest.main()
