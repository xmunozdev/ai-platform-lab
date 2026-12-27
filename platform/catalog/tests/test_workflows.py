"""platform/catalog/workflows.py (ADR 0042): workflow files are checked against the catalog, and what is generated is fresh.

Run: python3 -m unittest discover -s platform/catalog/tests -p 'test_*.py'
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "platform/catalog"))
import hosted  # noqa: E402
import mcp  # noqa: E402
import workflows  # noqa: E402

GOOD = """description: Team absences
trigger: chat
maxSteps: 3
steps:
  - id: absences
    tool: get_team_absences
  - id: summary
    agent: contoso-assistant
    ask: "Summarise {{absences}}"
"""


class WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ["platform/catalog", "tenants/contoso", hosted.COMPONENT, "platform/identity/keycloak/manifests/realms",
                  hosted.MODELS, hosted.CHAT_MODELS, "clients/opencode"] + [f.relative_to(ROOT).as_posix() for f in ROOT.glob("platform/*/*/mcp-server.yaml")]:
            (self.tmp / d).parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if (ROOT / d).is_dir() else shutil.copy)(ROOT / d, self.tmp / d)

    def put(self, text: str, name: str = "other", grant: bool = True) -> None:
        (self.tmp / workflows.DIR / f"{name}.yaml").write_text(text)
        if grant and "trigger: chat" in text and name == "other":  # the manager role may run it
            roles = (self.tmp / mcp.ROLES).read_text()
            (self.tmp / mcp.ROLES).write_text(roles.replace("workflows: [team-absences", "workflows: [other, team-absences"))

    def rejects(self, text: str, why: str, name: str = "other", grant: bool = True) -> None:
        self.put(text, name, grant)
        with self.assertRaises(mcp.CatalogError) as e:
            workflows.load(self.tmp)
        self.assertIn(why, str(e.exception))

    def test_a_tool_starts_only_a_chat_workflow_that_begins_with_an_approval(self) -> None:
        file = "platform/agent-runtime/hosted-agents/mcp-server.yaml"
        self.assertEqual(workflows.load(self.tmp)["leave-request"]["tool"]["name"], "request_leave")
        text = (self.tmp / file).read_text()
        for old, new, why in (("starts: leave-request", "starts: team-absences", "first step is an approval"),
                              ("starts: leave-request", "starts: jira-digest", "first step is an approval"),
                              ("{name: end,", "{name: employee,", "its params are"), ("example: \"2027-01-15\"}", "example: \"2027-01-15\", optional: true}", "not optional"),
                              ("    starts: leave-request\n", "", "access write: only")):
            with self.subTest(why=why, new=new):
                (self.tmp / file).write_text(text.replace(old, new))
                with self.assertRaisesRegex(mcp.CatalogError, why):
                    workflows.load(self.tmp)
        (self.tmp / file).write_text(text)
        self.rejects(GOOD.replace("get_team_absences", "request_leave"), "only an agent or a person calls it")

    def test_no_agent_can_be_given_a_decision(self) -> None:
        agent = self.tmp / "tenants/contoso/agents/contoso-assistant.yaml"
        text = agent.read_text()
        agent.write_text(text.replace("workflows:request_leave", "workflows:approve"))
        with self.assertRaisesRegex(mcp.CatalogError, "only a person decides"):
            mcp.load_all(self.tmp)
        agent.write_text(text.replace("workflows:request_leave", "workflows"))
        given = {t["name"] for t in mcp.tools(mcp.load_all(self.tmp)) if "contoso-assistant" in t["agents"]}
        self.assertTrue("request_leave" in given and not given & mcp.DECISIONS)

    def test_repo_is_fresh(self) -> None:
        self.assertEqual(hosted.stale(ROOT), [], "run python3 platform/catalog/hosted.py")

    def test_a_valid_workflow_is_a_model_with_a_scoped_runner_client(self) -> None:
        self.put(GOOD)
        for p, text in hosted.outputs(self.tmp).items():
            (self.tmp / p).write_text(text)
        self.assertEqual(hosted.stale(self.tmp), [])
        flows = json.loads((self.tmp / workflows.OUT / "catalog.json").read_text())["workflows"]
        files = {f"workflow-{p.stem}": yaml.safe_load(p.read_text()) for p in (self.tmp / workflows.DIR).glob("*.yaml")}
        self.assertEqual(sorted(flows), sorted(files))
        self.assertNotIn("identity", flows["workflow-leave-request"])  # after its approval it runs as the approver
        self.assertNotIn("identity", flows["workflow-team-absences"])
        models = [d["metadata"]["name"] for d in yaml.safe_load_all((self.tmp / workflows.OUT / "workflows.yaml").read_text())
                  if d["kind"] == "AgentgatewayModel"]
        self.assertEqual(models, [*sorted(n for n, wf in files.items() if wf["trigger"] == "chat"), "workflow-approvals"])  # not a timer's or a webhook's
        self.assertIn("workflow-other", models)
        listeners = {d["metadata"]["name"]: [r["sectionName"] for r in d["spec"]["parentRefs"]] for d in yaml.safe_load_all(
            (self.tmp / workflows.OUT / "workflows.yaml").read_text()) if d["kind"] == "AgentgatewayModel"}
        self.assertEqual((listeners["workflow-approvals"], listeners["workflow-other"]), (["web"], ["http", "web", "eval"]))
        realm = json.loads((self.tmp / hosted.REALM).read_text())
        scope = next(m for m in realm["scopeMappings"] if m["client"] == workflows.RUNNER)
        self.assertEqual(scope["roles"], ["workflow-runner"])  # only the timers' role: people ride in groups
        own = sorted(n for n in [c["clientId"] for c in realm["clients"]] + [r["name"] for r in realm["roles"]["realm"]] if n.startswith("workflow"))
        self.assertEqual(own, ["workflow-runner", "workflows"])  # no client or role per workflow
        runner = next(c for c in realm["clients"] if c["clientId"] == workflows.RUNNER)
        self.assertTrue(runner["serviceAccountsEnabled"] and runner["clientAuthenticatorType"] == "federated-jwt")
        account = next(u for u in realm["users"] if u.get("serviceAccountClientId") == workflows.RUNNER)
        self.assertEqual(account["realmRoles"], ["workflow-runner"])
        self.assertIn("workflow-runner", next(m for m in realm["scopeMappings"] if m["client"] == "lab-gateway-exchange")["roles"])

    def test_a_scheduled_workflow_runs_as_the_runner_and_is_never_a_chat_model(self) -> None:
        flows = json.loads((ROOT / workflows.OUT / "catalog.json").read_text())["workflows"]
        wf = flows["workflow-jira-digest"]
        self.assertEqual((wf["schedule"], "identity" in wf, "role" in wf), ("0 2 * * *", False, False))
        self.assertNotIn("workflow-jira-digest", (ROOT / hosted.CHAT_MODELS).read_text())
        self.assertNotIn("workflow-jira-digest", [d["metadata"]["name"] for d in yaml.safe_load_all(
            (ROOT / workflows.OUT / "workflows.yaml").read_text()) if d["kind"] == "AgentgatewayModel"])

    def test_a_scheduled_workflow_has_a_cron_no_role_and_only_its_own_tools(self) -> None:
        digest = (ROOT / workflows.DIR / "jira-digest.yaml").read_text()
        for bad, why in ((digest.replace("0 2 * * *", "61 2 * * *"), "five cron fields"),
                         (digest.replace("0 2 * * *", "0 2 * *"), "five cron fields"),
                         (digest.replace("trigger:", "role: employee\ntrigger:"), "needs exactly"),
                         (digest.replace("searchJiraIssuesUsingJql", "get_salary_bands"), "its roles must name workflow-runner"),
                         (digest + "  - id: ask\n    agent: contoso-assistant\n    ask: hi\n", "only tools run"),
                         (digest.replace("updated >= -1d", "{{input}}"), "is not an earlier step or one of requester"),
                         (digest + "  - id: ok\n    approval: {role: manager, text: hi}\n", "no approval step")):
            self.rejects(bad, why, "jira-digest")
        self.assertTrue(all(workflows.cron_ok(c) for c in ("* * * * *", "*/15 1-5 * * 1,3,5", "0 2 * * *", "0 0 1 1 7")))
        self.assertFalse(any(workflows.cron_ok(c) for c in ("", "* * * *", "60 * * * *", "* 24 * * *", "5-1 * * * *", "*/0 * * * *", "a * * * *")))

    def test_a_webhook_workflow_runs_as_the_runner_gets_the_issue_key_and_a_public_path_to_its_hook_port_only(self) -> None:
        flows = json.loads((ROOT / workflows.OUT / "catalog.json").read_text())["workflows"]
        wf = flows["workflow-jira-triage"]
        self.assertEqual((wf["webhook"], "schedule" in wf, "role" in wf), ("jira", False, False))
        self.assertNotIn("workflow-jira-triage", [d["metadata"]["name"] for d in yaml.safe_load_all(
            (ROOT / workflows.OUT / "workflows.yaml").read_text()) if d["kind"] == "AgentgatewayModel"])
        docs = {d["kind"]: d for d in yaml.safe_load_all((ROOT / workflows.OUT / "hooks.yaml").read_text())}
        rule = docs["HTTPRoute"]["spec"]["rules"][0]
        self.assertEqual((rule["matches"], rule["backendRefs"][0]["port"]),
                         ([{"path": {"type": "PathPrefix", "value": "/hooks/"}, "method": "POST"}], workflows.HOOK_PORT))
        triage = (ROOT / workflows.DIR / "jira-triage.yaml").read_text()
        for bad, why in ((triage.replace("jira}", "slack}"), "must be one of jira"),
                         (triage.replace("{{issue}}", "{{input}}"), "is not an earlier step or one of requester, issue"),
                         (triage.replace("getJiraIssue", "get_salary_bands"), "its roles must name workflow-runner"),
                         (triage + "  - id: ask\n    agent: contoso-assistant\n    ask: hi\n", "only tools run")):
            self.rejects(bad, why, "jira-triage")

    def test_the_portal_form_rebuilds_leave_request_as_the_file_in_git(self) -> None:
        # In its own process: the portal's changes.py loads its own copies of the catalog modules.
        script = (
            "import re, subprocess, sys, yaml; sys.path.insert(0, 'platform/experience/hub-portal/app'); import changes\n"
            "paths = set(subprocess.check_output(['git', 'ls-files'], text=True).split()) - {'tenants/contoso/workflows/leave-request.yaml'}\n"
            "rows = [dict(id='approval', kind='approval', target='manager', text='Leave for {{requester}} from {{start}} to {{end}}'),\n"
            "        dict(id='book', kind='tool', target='book_absence', text='employee={{requester}}\\nstart={{start}}\\nend={{end}}\\n"
            "requester={{requester}}\\napprover={{approver}}')]\n"
            "ROLES = 'tenants/contoso/roles.yaml'\n"
            "without = re.sub(r'    workflows: \\[\\]\\n', '', re.sub(r'(, )?\\bleave-request\\b(?(1)|(, )?)', '', open(ROLES).read()))\n"
            "read = lambda p: without if p == ROLES else open(p).read()\n"
            "grants = lambda text: {n: {k: sorted(v) for k, v in r.items()} for n, r in yaml.safe_load(text)['roles'].items()}\n"
            "files = changes.workflow_change(read, paths, 'leave-request', "
            "\"Book an employee's leave once a manager has approved it\", 'chat', 'employee', rows, '3')\n"
            "print(sorted(files)); print('leave-request' not in without and grants(files[ROLES]) == grants(open(ROLES).read())); sys.stdout.write(files['tenants/contoso/workflows/leave-request.yaml'])\n")
        out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        listed, roles_back, text = out.stdout.split("\n", 2)
        self.assertEqual(text, (ROOT / workflows.DIR / "leave-request.yaml").read_text())
        self.assertEqual((listed, roles_back), ("['tenants/contoso/roles.yaml', 'tenants/contoso/workflows/leave-request.yaml']", "True"))  # the role's grant, and the same outputs

    def test_unknown_tool_agent_step_or_trigger_fails(self) -> None:
        self.rejects(GOOD.replace("get_team_absences", "get_moon"), "unknown tool 'get_moon'")
        self.rejects(GOOD.replace("agent: contoso-assistant", "agent: nobody"), "unknown agent 'nobody'")
        self.rejects(GOOD.replace("    tool: get_team_absences", "    run: rm -rf /"), "one of tool, agent or if")
        self.rejects(GOOD.replace("trigger: chat", "trigger: cron"), "unknown trigger")
        self.rejects(GOOD.replace("get_team_absences", "approve"), "only a person calls it")
        self.setUp()  # the grants of the cases above are gone
        self.rejects(GOOD, "no role in tenants/contoso/roles.yaml grants it", grant=False)
        self.setUp()
        timer = GOOD.replace("trigger: chat", 'trigger: {schedule: "0 2 * * *"}').replace("get_team_absences", "getJiraIssue").replace(
            '  - id: summary\n    agent: contoso-assistant\n    ask: "Summarise {{absences}}"\n', "")
        (self.tmp / mcp.ROLES).write_text((self.tmp / mcp.ROLES).read_text().replace("[team-absences", "[other, team-absences"))
        self.rejects(timer, "a scheduled workflow runs as the runner's client", grant=False)

    def test_a_missing_or_unknown_parameter_and_an_agents_tool_fail(self) -> None:
        leave = (ROOT / workflows.DIR / "leave-request.yaml").read_text()
        self.rejects(GOOD.replace("get_team_absences", "get_me"), "only hosted agents may call get_me: use an agent step that asks contoso-coder")
        self.setUp()
        self.rejects(leave.replace('start: "{{start}}", ', ""), "book_absence needs start", "leave-request")
        self.rejects(leave.replace('start: "{{start}}"', 'start: ""'), "book_absence needs start", "leave-request")
        self.rejects(leave.replace('start: "{{start}}"', 'from: "{{start}}"'), "book_absence takes no from: it takes employee, start", "leave-request")
        self.put(leave, "leave-request")
        self.assertIn("leave-request", workflows.load(self.tmp))
        hr = self.tmp / "tenants/contoso/systems/contoso-hr/mcp-server.yaml"  # an optional one may be left out
        hr.write_text(hr.read_text().replace('example: "{{start}}"}', 'example: "{{start}}", optional: true}'))
        self.put(leave.replace('start: "{{start}}", ', ""), "leave-request")
        self.assertIn("leave-request", workflows.load(self.tmp))

    def test_after_an_approval_the_steps_run_as_the_approver(self) -> None:
        # A copy of the leave request: the booking runs as the approver, so its tools need the approval's role.
        leave = (ROOT / workflows.DIR / "leave-request.yaml").read_text()
        self.put(leave + "  - {id: more, agent: contoso-assistant, ask: hi}\n", "leave-request")
        self.assertIn("leave-request", workflows.load(self.tmp))  # an agent asked as the approver
        self.rejects(leave + "  - {id: mine, tool: get_my_absences}\n", "as the approver (role manager)", "leave-request")
        self.rejects(leave.replace("approval:\n      role: manager", "approval:\n      role: finance"), "its roles must include finance", "leave-request")
        before = leave.replace("  - id: approval\n", "  - id: early\n    tool: book_absence\n  - id: approval\n")
        self.rejects(before, "afterApproval: after an approval step", "leave-request")
        self.rejects(leave.replace("approval:\n      role: manager", "approval:\n      role: wizard"), "approval needs", "leave-request")
        self.rejects(leave.replace("{{approver}}", "{{nobody}}"), "is not an earlier step", "leave-request")

    def test_a_workflow_only_tool_cannot_run_as_the_user(self) -> None:
        self.rejects(GOOD.replace("tool: get_team_absences", "tool: book_absence"), "as the user")

    def test_a_reference_must_name_an_earlier_step(self) -> None:
        self.rejects(GOOD.replace("{{absences}}", "{{later}}"), "is not an earlier step")

    def test_an_if_needs_an_earlier_step_and_a_then(self) -> None:
        branch = "  - id: gate\n    if: {step: absences, contains: ABS}\n    then: [{id: more, agent: contoso-assistant, ask: hi}]\n"
        self.put(GOOD + branch)
        self.assertIn("other", workflows.load(self.tmp))
        self.rejects(GOOD + branch.replace("step: absences", "step: nope"), "if needs")
        self.rejects(GOOD + branch.replace("then: [{id: more, agent: contoso-assistant, ask: hi}]", "then: []"), "needs a then branch")

    def test_an_editor_gets_every_steps_error_in_reading_order(self) -> None:
        tools = {t["name"]: t for t in mcp.tools(mcp.load_all(ROOT))}
        errors = lambda w: workflows.step_errors(w, tools, {"contoso-assistant"}, {"manager"})
        for path in sorted((ROOT / workflows.DIR).glob("*.yaml")):
            self.assertEqual(set(errors(yaml.safe_load(path.read_text()))), {""}, path.name)
        got = errors({"trigger": "chat", "steps": [
            {"id": "a", "tool": "nope"}, {"id": "b", "if": {"step": "a", "contains": "x"}, "then": [{"id": "c", "agent": "nobody", "ask": "x"}],
                                          "else": [{"id": "d", "tool": "get_my_absences"}]}, {"id": "a", "tool": "get_my_absences"}]})
        for text, want in zip(got, ("unknown tool 'nope'", "", "unknown agent 'nobody'", "", "needs a unique id"), strict=True):
            self.assertTrue(text.startswith(want) and bool(text) == bool(want), (text, want))

    def test_max_steps_is_bounded(self) -> None:
        self.rejects(GOOD.replace("maxSteps: 3", "maxSteps: 99"), "maxSteps must be 1-20")


if __name__ == "__main__":
    unittest.main()
