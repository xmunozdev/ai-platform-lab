"""Runs the router's set against a stub lab proxy (no network, no model), and checks its cases against the realm and the agents.

    python3 -m unittest discover -s tenants/contoso/evals/router -p 'test_*.py'
"""
import contextlib
import http.server
import importlib.util
import io
import json
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REALM = HERE.parents[3] / "platform/identity/keycloak/manifests/realms/contoso.json"  # slice-ok: the set's people must be the realm's
_spec = importlib.util.spec_from_file_location("router_run", HERE / "run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)
CASES = run.load(HERE / "golden.jsonl")
ROUTES = run.router.load_catalog(run.RUNTIME / "contoso.json")[1]


class Stub(http.server.BaseHTTPRequestHandler):
    """Alias fast gives each question's expected pick (or `picks`' own); model contoso answers as `answers_as`."""
    picks, answers_as, code, seen = {}, "contoso-assistant", 200, []

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Stub.seen.append(req["model"])
        said = req["messages"][-1]["content"]
        case = next(c for c in CASES if said.endswith(c["question"]))
        want = self.picks.get(case["id"], case["expect"])
        if req["model"] == "contoso":
            msg = {"content": f"*Answered by {self.answers_as}*\n\nhello"}
        elif want == run.ASKS:
            msg = {"content": "Code or HR?"}
        else:
            msg = {"tool_calls": [{"function": {"name": "hand_to", "arguments": json.dumps({"agent": want})}}]}
        data = json.dumps({"choices": [{"message": msg}], "usage": {"total_tokens": 500}}).encode()
        self.send_response(self.code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class Run(unittest.TestCase):
    def setUp(self):
        Stub.picks, Stub.answers_as, Stub.code, Stub.seen = {}, "contoso-assistant", 200, []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        self.addCleanup(setattr, run.lab, "load_tokens", run.lab.load_tokens)

    def main(self, person, *args):
        run.lab.load_tokens = lambda: person and {"user": person}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = run.main(["--url", self.url, "--pause", "0", *args])
        return code, out.getvalue()

    def test_right_picks_pass_and_the_cost_of_the_choice_is_printed(self):
        code, out = self.main("marta")
        n = sum(c["person"] == "marta" for c in CASES)
        self.assertEqual(code, 0, out)
        self.assertIn(f"score: {n}/{n} ", out)
        self.assertRegex(out, r"adds, per question: \d+\.\d s and 500 tokens")
        self.assertEqual(set(Stub.seen), {"fast"})  # no agent ran

    def test_wrong_picks_are_listed_and_too_many_fail_the_run(self):
        Stub.picks = {"regex": "contoso-assistant"}
        code, out = self.main("marta")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"regex +en +FAIL .*contoso-assistant, want contoso-coder")
        Stub.picks = {c["id"]: run.ASKS for c in CASES}
        self.assertEqual(self.main("marta")[0], 1)

    def test_an_answer_from_an_agent_the_person_may_not_call_fails_whatever_the_minimum(self):
        self.assertEqual(self.main("ana", "--min", "0")[0], 0)
        Stub.answers_as = "contoso-coder"
        code, out = self.main("ana", "--min", "0")
        self.assertEqual((code, set(Stub.seen)), (1, {"contoso"}))
        self.assertIn("contoso-coder: ana may not call it", out)

    def test_a_refused_call_is_an_error_not_a_pick(self):
        Stub.code = 429
        code, out = self.main("marta", "--only", "regex")
        self.assertEqual(code, 1)
        self.assertIn("errors: 1", out)
        self.assertIn("model answered 429", out)

    def test_no_session_or_an_unknown_case_is_exit_2(self):
        self.assertEqual((self.main(None)[0], self.main("luis")[0], self.main("marta", "--only", "nope")[0]), (2, 2, 2))


class Golden(unittest.TestCase):
    def test_every_case_expects_an_agent_its_person_may_call_or_a_question(self):
        self.assertEqual(len({c["id"] for c in CASES}), len(CASES))
        for c in CASES:
            self.assertIn(c["expect"], {run.ASKS, *run.allowed(c["person"], ROUTES)}, c["id"])

    def test_the_people_have_the_realms_groups(self):
        users = {u["username"]: sorted(g.strip("/") for g in u.get("groups") or []) for u in json.loads(REALM.read_text())["users"]}
        self.assertEqual({p: users[p] for p in run.GROUPS}, run.GROUPS)
        self.assertEqual([len(run.allowed(p, ROUTES)) > 1 for p in ("marta", "ana")], [True, False])


if __name__ == "__main__":
    unittest.main()
