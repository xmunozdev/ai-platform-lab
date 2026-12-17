"""workflows/workflow.py against a fake Keycloak and lab-gateway (no network, no model)."""
import json
import os
import pathlib
import sys
import unittest

os.environ.setdefault("AGENT_NAME", "contoso-assistant")
HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE / "workflows"))
sys.path.insert(0, str(HERE))
import agent  # noqa: E402
import workflow  # noqa: E402
from test_agent import jwt  # noqa: E402  (also points agent.py at a fake pod token)

WF = {"workflow-team": {"name": "team", "role": "manager", "maxSteps": 4, "steps": [
    {"id": "absences", "tool": "get_team_absences"},
    {"id": "found", "if": {"step": "absences", "contains": "ABS-"},
     "then": [{"id": "summary", "agent": "contoso-assistant", "ask": "Summarise: {{absences}}"}],
     "else": [{"id": "none", "agent": "contoso-assistant", "ask": "Say nothing to report."}]}]}}


def token(roles):
    import base64
    part = base64.urlsafe_b64encode(json.dumps({"realm_access": {"roles": roles}}).encode()).decode().rstrip("=")
    return f"h.{part}.s"


class Fake:
    """Keycloak, /mcp and the hosted agent; `roles` are the user's, `listed` the tools /mcp shows them."""

    def __init__(self, roles=("manager",), listed=("get_team_absences",), rows="ABS-4 luis-report", agent_code=200):
        self.roles, self.listed, self.rows, self.agent_code, self.asked, self.tools = roles, listed, rows, agent_code, [], []

    def __call__(self, url, data, headers, timeout):
        if url == agent.TOKEN_URL:
            return 200, {}, json.dumps({"access_token": token(list(self.roles))})
        if url.endswith("/mcp"):
            msg = json.loads(data)
            if msg["method"] == "initialize":
                return 200, {"Mcp-Session-Id": "s"}, '{"jsonrpc":"2.0","id":1,"result":{}}'
            if msg["method"] == "tools/list":
                return 200, {}, json.dumps({"result": {"tools": [{"name": n} for n in self.listed]}})
            if msg["method"] == "tools/call":
                self.tools.append(msg["params"]["name"])
                return 200, {}, json.dumps({"result": {"content": [{"type": "text", "text": self.rows}]}})
            return 202, {}, ""
        body = json.loads(data)
        self.asked.append((body["model"], body["messages"][0]["content"]))
        if self.agent_code != 200:
            return self.agent_code, {}, "{}"
        return 200, {}, json.dumps({"choices": [{"message": {"content": "agent: " + body["messages"][0]["content"]}}]})


class RunTests(unittest.TestCase):
    def run_wf(self, fake, wf=WF):
        return workflow.run(wf, "workflow-team", jwt(["contoso-assistant"]), fake)

    def test_steps_run_as_the_user_and_the_answer_lists_each(self):
        f = Fake()
        text, r = self.run_wf(f)
        self.assertEqual(f.tools, ["get_team_absences"])
        self.assertEqual(f.asked, [("contoso-assistant", "Summarise: ABS-4 luis-report")])
        self.assertIn("- absences (tool get_team_absences): done", text)
        self.assertIn("- found (if): then", text)
        self.assertIn("- summary (agent contoso-assistant): done", text)
        self.assertTrue(text.endswith("agent: Summarise: ABS-4 luis-report"))

    def test_if_takes_the_else_branch_when_the_result_lacks_the_text(self):
        f = Fake(rows="nothing")
        text, _ = self.run_wf(f)
        self.assertIn("- found (if): else", text)
        self.assertEqual(f.asked, [("contoso-assistant", "Say nothing to report.")])

    def test_a_tool_the_user_is_not_offered_fails_the_run(self):
        f = Fake(listed=())
        text, _ = self.run_wf(f)
        self.assertEqual(f.tools, [])
        self.assertIn("- absences (tool get_team_absences): failed", text)
        self.assertIn("- found (if): skipped", text)
        self.assertIn("Workflow team: failed", text)
        self.assertTrue(text.endswith("Not available to you"))

    def test_an_agent_that_refuses_the_user_fails_the_step(self):
        text, _ = self.run_wf(Fake(agent_code=403))
        self.assertIn("- summary (agent contoso-assistant): failed", text)
        self.assertTrue(text.endswith("Not available to you"))

    def test_a_user_without_the_role_is_forbidden_and_runs_nothing(self):
        f = Fake(roles=("employee",))
        with self.assertRaises(agent.Forbidden):
            self.run_wf(f)
        self.assertEqual(f.tools, [])

    def test_a_token_not_issued_for_the_runner_is_refused(self):
        with self.assertRaises(agent.Refused):
            workflow.run(WF, "workflow-team", jwt(["lab-gateway"]), Fake())

    def test_the_run_stops_after_max_steps(self):
        wf = {"workflow-team": {**WF["workflow-team"], "maxSteps": 1}}
        f = Fake()
        text, _ = self.run_wf(f, wf)
        self.assertEqual(f.asked, [])
        self.assertTrue(text.endswith("Stopped: this run reached its limit of 1 steps."))


if __name__ == "__main__":
    unittest.main()
