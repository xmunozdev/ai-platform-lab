"""platform/catalog/mcp.py (ADR 0027): generated files are fresh, and the generator rejects unsafe entries.

Run: python3 -m unittest discover -s platform/catalog/tests -p 'test_*.py'
"""
import ast
import datetime
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "platform/catalog"))
import chat_prompt  # noqa: E402
import mcp  # noqa: E402

HR = (ROOT / "tenants/contoso/systems/contoso-hr/mcp-server.yaml").read_text()
TOOL = "  - {name: get_my_absences, access: read, flow: [private], about: \"Lists the person's own booked leave\", params: []}\n"
ROLES = "tenants/contoso/roles.yaml"
ASSISTANT = "tenants/contoso/agents/contoso-assistant.yaml"
CODER = "tenants/contoso/agents/contoso-coder.yaml"


class McpCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        # A copy of everything the generator reads and writes, so a test can break it.
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ("platform/catalog", "platform/tools/web-search", "platform/agent-runtime/hosted-agents", "tenants/contoso", mcp.MANIFESTS,
                  "platform/experience/hub-portal/manifests"):
            shutil.copytree(ROOT / d, self.tmp / d)

    def edit(self, rel: str, old: str, new: str) -> None:
        p = self.tmp / rel
        self.assertIn(old, p.read_text())
        p.write_text(p.read_text().replace(old, new, 1))

    def rejects(self, want: str, rel: str = "tenants/contoso/systems/contoso-hr/mcp-server.yaml", old: str = TOOL, new: str = TOOL) -> None:
        self.edit(rel, old, new)
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn(want, str(e.exception))

    def test_generated_files_are_fresh(self) -> None:
        out = subprocess.run(["python3", str(ROOT / "platform/catalog/mcp.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_a_bad_parameter_list_fails(self) -> None:
        for bad in ("[{name: day}]", '[{name: day, about: "", example: x}]', "[{name: day, about: a, example: x, optional: false}]",
                    "[{name: day, about: a, example: x}, {name: day, about: b, example: y}]", "[{name: a day, about: a, example: x}]", "day"):
            self.setUp()
            self.rejects("params: a list of", new=TOOL.replace("params: []", f"params: {bad}"))

    def test_params_without_what_the_tool_does_fail(self) -> None:
        self.rejects("about (one line) and params go together", new=TOOL.replace("about:", "x:").replace(', x: "Lists the person\'s own booked leave"', ""))

    def test_our_servers_parameters_are_their_codes(self) -> None:
        for s in mcp.load_all():
            called = {t["name"]: {p["name"]: "optional" in p for p in t["params"]} if "params" in t else None
                      for t in s["tools"] if t["name"] not in mcp.DECISIONS and "starts" not in t}  # starts: the runner lists it from the catalog
            if mcp.agent_only(s):
                continue
            self.assertNotIn(None, called.values(), f"{s['file']}: a tool a workflow may call needs params")
            home = (ROOT / s["file"]).parent
            if not mcp.in_cluster(s):
                continue  # a SaaS server: tenants/contoso/evals/endpoint compares it live
            if (home / "app/server.py").is_file():
                code = {}
                for f in ast.walk(ast.parse((home / "app/server.py").read_text())):
                    if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef) and any(ast.unparse(d).startswith("mcp.tool") for d in f.decorator_list):
                        names = [a.arg for a in f.args.args]
                        code[f.name] = {n: i >= len(names) - len(f.args.defaults) for i, n in enumerate(names)}
            else:
                tree = ast.parse((home / "manifests/workflows/workflow.py").read_text())
                listed = next(ast.literal_eval(a.value) for a in tree.body if isinstance(a, ast.Assign) and ast.unparse(a.targets[0]) == "TOOLS")
                code = {t["name"]: {p: p not in t["inputSchema"].get("required", []) for p in t["inputSchema"]["properties"]} for t in listed}
            self.assertEqual({n: code.get(n) for n in called}, called, s["file"])

    def test_hand_edit_is_stale(self) -> None:
        self.assertEqual(mcp.stale(self.tmp), [])
        self.edit(f"{mcp.MANIFESTS}/tool-allowlist.yaml", '"hr", "finance"', '"hr", "finance", "employee"')
        self.edit("platform/catalog/README.md", "`cite-sources`, `web-research`, `absence-summary` |", "`cite-sources` |")
        self.assertEqual(mcp.stale(self.tmp), [f"{mcp.MANIFESTS}/tool-allowlist.yaml", "platform/catalog/README.md"])

    def test_catalog_edit_without_rerun_is_stale(self) -> None:
        self.edit(ROLES, "    groups: [finance]\n", "    groups: [finance, auditors]\n")
        self.assertIn(f"{mcp.MANIFESTS}/tool-allowlist.yaml", mcp.stale(self.tmp))
        self.assertIn(mcp.PORTAL, mcp.stale(self.tmp))

    def test_rejects_a_field_without_a_description(self) -> None:
        # Control: the documented catalog loads.
        mcp.load_all(self.tmp)
        mcp.load_inventory(self.tmp)
        self.rejects("field tools.note has no description in platform/catalog/schema.yaml",
                     new=TOOL.replace("}", ", note: x}"))
        self.edit("tenants/contoso/agents/inventory.yaml", "    risk: minimal\n", "    risk: minimal\n    retired: false\n")
        with self.assertRaisesRegex(mcp.CatalogError, "field retired has no description"):
            mcp.load_inventory(self.tmp)

    def test_rejects_an_agent_file_field_without_a_description(self) -> None:
        self.edit(CODER, "model: coder\n", "model: coder\ncolor: blue\n")
        with self.assertRaisesRegex(mcp.CatalogError, "contoso-coder.yaml: field color has no description"):
            mcp.load_inventory(self.tmp)

    def test_rejects_tool_without_role(self) -> None:
        self.edit(ROLES, "get_my_absences, ", "")
        with self.assertRaisesRegex(mcp.CatalogError, "contoso-hr/mcp-server.yaml: tool get_my_absences: no role in tenants/contoso/roles.yaml grants it"):
            mcp.load_all(self.tmp)
        self.setUp()
        self.edit(ROLES, "get_my_absences, ", "get_my_absences, no_such_tool, ")
        with self.assertRaisesRegex(mcp.CatalogError, "role employee: no such tool no_such_tool"):
            mcp.load_all(self.tmp)
        self.setUp()
        self.edit(ROLES, "    groups: [finance]\n", "    groups: []\n")
        with self.assertRaisesRegex(mcp.CatalogError, "role finance-analyst: needs groups"):
            mcp.load_all(self.tmp)

    def test_a_role_only_in_roles_yaml_grants_its_groups_the_tool_without_a_realm_role(self) -> None:
        self.edit(ROLES, "  finance-analyst:\n    groups: [finance]\n", "  finance-analyst:\n    groups: [finance, auditors]\n")
        rule = "\n".join(mcp.allowlist(mcp.load_all(self.tmp)))
        self.assertIn('g in ["hr", "finance", "auditors"]', rule)

    def test_rejects_write_tool(self) -> None:
        self.rejects("contoso-hr/mcp-server.yaml: tool get_my_absences: access write: only", new=TOOL.replace("read", "write"))
        self.setUp()
        # A listed write tool, but not on a linkedAccount server.
        self.rejects("contoso-hr/mcp-server.yaml: tool create_branch: access write: only",
                     new=TOOL + TOOL.replace("get_my_absences", "create_branch").replace("read", "write"))
        self.setUp()
        self.rejects("contoso-hr/mcp-server.yaml: tool updateAbsence: write tool",
                     new=TOOL + TOOL.replace("get_my_absences", "updateAbsence"))

    def test_every_tool_says_what_it_does_to_a_run(self) -> None:
        for new, want in ((TOOL.replace(", flow: [private]", ""), "flow must list one or more of"),
                          (TOOL.replace("[private]", "[secret]"), "flow must list one or more of"),
                          (TOOL.replace("[private]", "[egress]"), "a read tool's result is untrusted, private or both")):
            self.rejects(want, new=new)
            self.edit("tenants/contoso/systems/contoso-hr/mcp-server.yaml", new, TOOL)
        self.rejects("a write tool is egress", rel="tenants/contoso/tools/github.yaml", old="create_branch, access: write, flow: [egress]",
                     new="create_branch, access: write, flow: [private]")

    def test_own_when_needs_an_owner_and_a_way_to_know_the_user(self) -> None:
        rel = "tenants/contoso/tools/github.yaml"
        for old, new, want in (("{user: owner, ", "{", "user required"), ("branch: ref", "branch: owner", "each argument once"),
                               ("any: [path, fields]", "any: path", "ownWhen: want"),
                               (", whoami: login", "", "one tool of the server needs whoami"),
                               ("flow: [untrusted, private], ownWhen", "flow: [private], ownWhen", "only on a read tool whose flow is untrusted and private")):
            self.rejects(want, rel=rel, old=old, new=new)
            self.setUp()

    def test_a_tool_only_the_runners_role_holds_is_nobodys_own(self) -> None:
        self.edit("tenants/contoso/systems/contoso-hr/mcp-server.yaml", TOOL, TOOL + TOOL.replace("get_my_absences", "runner_only"))
        self.edit(ROLES, "  workflow-runner:\n    realmRoles: [workflow-runner]\n    tools: [", "  workflow-runner:\n    realmRoles: [workflow-runner]\n    tools: [runner_only, ")
        servers = mcp.load_all(self.tmp)
        self.assertNotIn("runner_only", {t["name"] for t in mcp.own_tools(servers)})
        self.assertIn('mcp.tool.name in ["runner_only"]', "\n".join(mcp.allowlist(servers)))
        self.setUp()
        self.edit(ROLES, "realmRoles: [workflow-runner]", "realmRoles: [workflow-runner, workflow-x]")
        with self.assertRaisesRegex(mcp.CatalogError, "role workflow-runner: a timer runs as the runner's role workflow-runner"):
            mcp.load_all(self.tmp)

    def test_no_user_holds_a_workflow_role(self) -> None:
        realm = json.loads((ROOT / "platform/identity/keycloak/manifests/realms/contoso.json").read_text())
        holders = [u["username"] for u in realm["users"] if any(r.startswith(mcp.WORKFLOW_ROLE) for r in u.get("realmRoles", []))
                   and not u["username"].startswith("service-account-")]
        mapped = [m["client"] for m in realm["scopeMappings"] if any(r.startswith(mcp.WORKFLOW_ROLE) for r in m["roles"])]
        self.assertEqual((holders, mapped), ([], ["lab-gateway-exchange", "workflows"]))  # the exchange, and the runner itself

    def test_rejects_tool_on_two_servers(self) -> None:
        self.rejects("contoso-hr/mcp-server.yaml: tool getJiraIssue: also on tenants/contoso/tools/atlassian-rovo.yaml",
                     new=TOOL + TOOL.replace("get_my_absences", "getJiraIssue"))

    def test_rejects_inline_credential(self) -> None:
        self.rejects("contoso-hr/mcp-server.yaml: inline credential at auth.headers",
                     old="  obo: {audience: contoso-hr}\n",
                     new="  obo: {audience: contoso-hr}\n  headers: {Authorization: x}\n")
        self.setUp()
        self.rejects("atlassian-rovo.yaml: inline credential at auth.secret.key",
                     rel="tenants/contoso/tools/atlassian-rovo.yaml", old="key: authorization}",
                     new="key: 'Basic ZmFrZTpmYWtl'}")
        self.setUp()
        self.rejects("atlassian-rovo.yaml: inline credential at token", rel="tenants/contoso/tools/atlassian-rovo.yaml",
                     old="tenantBinding: true\n", new="tenantBinding: true\ntoken: fake\n")

    def test_auth_none_only_for_public_data(self) -> None:
        self.rejects("contoso-hr/mcp-server.yaml: auth: none needs dataClass: public (got 'confidential')",
                     old="auth:\n  obo: {audience: contoso-hr}\n", new="auth: none\n")
        self.setUp()
        self.rejects("auth must be", old="auth:\n  obo: {audience: contoso-hr}\n", new="auth: anonymous\n")

    def test_auth_none_server_gets_no_credential(self) -> None:
        servers = mcp.load_all(ROOT)
        ws = [s for s in servers if s["auth"] == "none"]
        self.assertIn("web-search", [s["target"] for s in ws])
        for s in ws:
            target = mcp.targets([s])
            self.assertFalse(any("auth" in l or "secretRef" in l for l in target), target)
            self.assertEqual([], mcp.exchanges([s]))

    def test_obo_server_gets_an_exchange_and_skips_tenant_binding(self) -> None:
        servers = mcp.load_all(ROOT)
        self.assertEqual(["lab-mcp-contoso-hr-exchange", "lab-mcp-workflows-exchange"],
                         [l.split("name: ")[1].rstrip("}") for l in mcp.exchanges(servers) if l.startswith("metadata")])
        tenant = "\n".join(mcp.guardrails(servers)).split("# Set cloudId")[1]
        self.assertIn("'get_salary_bands'", tenant)
        self.assertNotIn("getJiraIssue", tenant)

    def add_tool_slice(self) -> None:
        """A tool component `notes` in its own folder: its catalog entry and its Service."""
        home = self.tmp / "platform/tools/notes"
        (home / "manifests").mkdir(parents=True)
        (home / "mcp-server.yaml").write_text(
            "target: a-notes\ntitle: Notes\ndescription: Notes\nowner: it\ntier: internal\ndataClass: internal\n"
            "url: http://notes-mcp.tools.svc.cluster.local:8080/mcp\nauth:\n  obo: {audience: notes}\ntenantBinding: false\n"
            "tools:\n  - {name: list_notes, access: read, flow: [private]}\n")
        (home / "manifests/notes.yaml").write_text(
            "apiVersion: v1\nkind: Service\nmetadata:\n  name: notes-mcp\n  namespace: tools\n"
            "  labels: {lab.ai/mcp-server: a-notes}\n  annotations: {agentgateway.dev/mcp-target-name: a-notes}\n"
            "spec:\n  ports: [{port: 8080, appProtocol: agentgateway.dev/mcp}]\n")
        self.edit(ROLES, "    groups: [finance]\n    tools: [", "    groups: [finance]\n    tools: [list_notes, ")

    def test_a_tool_slice_is_aggregated_into_the_gateway(self) -> None:
        before = mcp.targets(mcp.load_all(self.tmp))
        self.add_tool_slice()
        servers = mcp.load_all(self.tmp)
        self.assertEqual([], mcp.unregistered(servers, self.tmp))
        added = ["- name: a-notes", "  selector:", "    namespaces: {matchLabels: {kubernetes.io/metadata.name: tools}}",
                 "    services: {matchLabels: {lab.ai/mcp-server: a-notes}}"]
        after = mcp.targets(servers)
        at = after.index(added[0])
        self.assertEqual((added, before), (after[at:at + 4], after[:at] + after[at + 4:]))  # nothing else changes
        self.assertEqual(["- name: atlassian", "- name: github"], [l for l in after if l.startswith("- name")][:2])  # as the e2e overlay's indexes
        self.assertIn("sectionName: a-notes}", "\n".join(mcp.exchanges(servers)))
        self.assertIn('["list_notes"]', "\n".join(mcp.allowlist(servers)))

    def test_a_service_the_gateway_would_not_find_or_name_is_reported(self) -> None:
        self.add_tool_slice()
        svc = "platform/tools/notes/manifests/notes.yaml"
        good = (self.tmp / svc).read_text()
        for old, new, why in (("lab.ai/mcp-server: a-notes", "app: notes", "label lab.ai/mcp-server is None, want 'a-notes'"),
                              ("mcp-target-name: a-notes", "mcp-target-name: other", "is 'other', want 'a-notes'"),
                              (", appProtocol: agentgateway.dev/mcp", "", "is [], want [8080]"),
                              ("name: notes-mcp", "name: notes", "want one Service notes-mcp")):
            (self.tmp / svc).write_text(good.replace(old, new))
            lost = mcp.unregistered(mcp.load_all(self.tmp), self.tmp)
            self.assertIn(why, "\n".join(lost))

    def test_a_labelled_service_without_a_catalog_entry_is_reported(self) -> None:
        stray = self.tmp / "platform/tools/stray/manifests/stray.yaml"
        stray.parent.mkdir(parents=True)
        stray.write_text("kind: Service\nmetadata: {name: stray, namespace: tools, labels: {lab.ai/mcp-server: contoso-hr}}\n")
        self.assertEqual(["platform/tools/stray/manifests/stray.yaml: Service stray has label lab.ai/mcp-server but no catalog entry"],
                         mcp.unregistered(mcp.load_all(self.tmp), self.tmp))

    def test_a_server_file_in_the_other_kinds_place_is_rejected(self) -> None:
        shutil.move(self.tmp / "platform/tools/web-search/mcp-server.yaml", self.tmp / "tenants/contoso/tools/web-search.yaml")
        with self.assertRaisesRegex(mcp.CatalogError, "tools/web-search.yaml: a server in the cluster is <its component>/mcp-server.yaml"):
            mcp.load_all(self.tmp)

    def test_write_tools_are_rejected_off_coder_branches(self) -> None:
        guard = "\n".join(mcp.guardrails(mcp.load_all(ROOT))).split("# Set cloudId")[0]
        self.assertIn("reject: writes go only to branches starting with coder/", guard)
        self.assertIn("mcp.params.arguments.head.startsWith('coder/')", guard)  # create_pull_request
        self.assertIn("mcp.params.arguments.branch.startsWith('coder/')", guard)
        self.assertIn("reject: writes under .github/ are not allowed", guard)


    def inventory_rejects(self, want: str, old: str, new: str, rel: str = mcp.INVENTORY) -> None:
        self.edit(rel, old, new)
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        self.assertIn(want, str(e.exception))

    def test_inventory_rejects_missing_owner_or_unknown_tier(self) -> None:
        self.inventory_rejects("skill web-research: needs exactly owner, tier",
                               "web-research: {owner: ai-platform, tier: internal}", "web-research: {tier: internal}")
        self.setUp()
        self.inventory_rejects("agent jira-digest: tier 'gold'", "    tier: internal\n", "    tier: gold\n")
        self.setUp()
        self.inventory_rejects("contoso-assistant.yaml: tier 'gold'", "\ntier: internal\n", "\ntier: gold\n", ASSISTANT)

    def first_line(self, field: str) -> str:
        """contoso-assistant's `<field>: …` line, whatever its value."""
        m = re.search(rf"^{field}: .*\n", (self.tmp / ASSISTANT).read_text(), re.M)
        assert m, field
        return m.group(0)

    def test_inventory_rejects_agent_without_ai_act_field_or_with_unknown_value(self) -> None:
        for field in ("purpose", "risk", "oversight", "reviewed"):
            self.setUp()
            self.inventory_rejects("contoso-assistant.yaml: needs exactly", self.first_line(field), "", ASSISTANT)
        for field, value, want in (("purpose", "''", "no purpose"), ("risk", "unacceptable", "risk 'unacceptable' not in"),
                                   ("oversight", "sometimes", "oversight 'sometimes' not in"),
                                   ("reviewed", "last spring", "reviewed 'last spring' is not a YYYY-MM-DD date")):
            self.setUp()
            self.inventory_rejects(f"contoso-assistant.yaml: {want}", self.first_line(field), f"{field}: {value}\n", ASSISTANT)

    def test_review_older_than_180_days_is_overdue_naming_the_agent(self) -> None:
        self.edit(ASSISTANT, self.first_line("reviewed"), "reviewed: 2026-01-01\n")
        late = lambda today: [l for l in mcp.overdue(self.tmp, today) if "contoso-assistant" in l]
        self.assertEqual([], late(datetime.date(2026, 6, 30)))  # 180 days
        self.assertEqual(["agent contoso-assistant: reviewed 2026-01-01, over 180 days ago: review its purpose, "
                          "risk and oversight in tenants/contoso/agents/contoso-assistant.yaml"], late(datetime.date(2026, 7, 1)))

    def test_portal_and_readme_show_the_ai_act_fields(self) -> None:
        inv = mcp.load_inventory(self.tmp)["agents"]
        out = mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        portal = json.loads(out[mcp.PORTAL])["agents"]
        for name, e in inv.items():
            fields = (e["purpose"], e["risk"], e["oversight"], str(e["reviewed"]))
            self.assertEqual(fields, tuple(portal[name][k] for k in ("purpose", "risk", "oversight", "reviewed")))
            self.assertIn(f"| {fields[0]} | {e['owner']} | {e['tier']} | {' | '.join(fields[1:])} |", out["platform/catalog/README.md"])

    def test_inventory_rejects_a_skill_without_entry_and_an_agent_that_is_also_a_file(self) -> None:
        self.inventory_rejects("skill cite-sources has no entry", "  cite-sources: {owner: ai-platform, tier: internal}\n", "")
        self.setUp()
        (self.tmp / "tenants/contoso/agents/jira-digest.yaml").write_text((self.tmp / ASSISTANT).read_text())
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        self.assertIn("agent jira-digest is also tenants/contoso/agents/jira-digest.yaml", str(e.exception))

    def test_kagent_agent_gets_its_tools_in_its_manifest(self) -> None:
        self.edit(mcp.INVENTORY, "tools: [atlassian:searchJiraIssuesUsingJql, atlassian:getJiraIssue]",
                  "tools: [atlassian:searchJiraIssuesUsingJql]")
        agent = mcp.outputs(mcp.load_all(self.tmp), self.tmp)["tenants/contoso/agents/jira-digest/manifests/agent.yaml"]
        self.assertIn("- searchJiraIssuesUsingJql\n", agent)
        self.assertNotIn("- getJiraIssue\n", agent)
        self.setUp()
        self.inventory_rejects("agent jira-digest: no kagent Agent jira-digest in platform/x.yaml",
                               "manifest: tenants/contoso/agents/jira-digest/manifests/agent.yaml", "manifest: platform/x.yaml")

    def test_an_agent_lists_servers_or_single_tools_and_changes_no_other_agent(self) -> None:
        def granted() -> dict[str, list[str]]:
            return {t["name"]: sorted(t["agents"]) for t in mcp.tools(mcp.load_all(self.tmp))}
        before = granted()
        self.assertEqual(before["get_salary_bands"], ["contoso-assistant"])
        self.edit(CODER, "tools: [github, penpot, web-search]", "tools: [github, penpot, web-search, contoso-hr:get_salary_bands]")
        after = granted()
        self.assertEqual(after["get_salary_bands"], ["contoso-assistant", "contoso-coder"])
        self.assertEqual({k: v for k, v in after.items() if k != "get_salary_bands"},
                         {k: v for k, v in before.items() if k != "get_salary_bands"})

    def test_an_unknown_server_or_tool_in_an_agents_tools_is_rejected(self) -> None:
        self.inventory_rejects("tools: 'contoso-hrr:get_team_absences': no server 'contoso-hrr'", "tools: [atlassian, contoso-hr:get_team_absences,",
                               "tools: [atlassian, contoso-hrr:get_team_absences,", ASSISTANT)
        self.setUp()
        self.inventory_rejects("tools: 'github:get_meh': server github has no tool 'get_meh'", "tools: [github, penpot, web-search]",
                               "tools: [github:get_meh, penpot, web-search]", CODER)

    def test_a_linked_account_tool_no_agent_has_is_rejected(self) -> None:
        self.inventory_rejects("auth linkedAccount needs an agent with it", "tools: [github, penpot, web-search]",
                               "tools: [github:create_branch, penpot, web-search]", CODER)

    def test_a_service_tool_no_agent_has_is_rejected(self) -> None:
        self.inventory_rejects("auth service needs an agent with it", "tools: [github, penpot, web-search]", "tools: [github, web-search]", CODER)

    def test_a_service_server_is_called_only_by_the_agents_listing_it(self) -> None:
        servers = mcp.load_all(self.tmp)
        rule = "\n".join(mcp.allowlist(servers, hosted=["contoso-assistant", "contoso-coder"]))
        self.assertIn('"list_designs",', rule)
        self.assertIn('jwt.azp in ["contoso-coder"]', rule.split('"get_design_tokens"')[1].split("- |-")[0])
        self.assertNotIn("list_designs", [t["name"] for t in mcp.own_tools(servers)])

    def add_skill(self, tools: str, name: str = "team-view") -> None:
        d = self.tmp / "tenants/contoso/agents/skills" / name
        d.mkdir()
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Team view\ntools: {tools}\n---\nSummarise the team.\n")
        self.edit(mcp.INVENTORY, "skills:\n  cite-sources", f"skills:\n  {name}: {{owner: hr-platform, tier: internal}}\n  cite-sources")

    def test_an_agents_skills_change_reaches_the_table(self) -> None:
        self.edit(ASSISTANT, "skills: [cite-sources, web-research, absence-summary]", "skills: [cite-sources]")
        self.assertIn("platform/catalog/README.md", mcp.stale(self.tmp))

    def test_a_skill_added_with_files_gives_its_text_and_tools_to_the_agents_listing_it(self) -> None:
        self.add_skill("[contoso-hr:get_team_absences]")
        self.edit(CODER, "skills: [web-research]", "skills: [web-research, team-view]")
        granted = {t["name"]: t["agents"] for t in mcp.tools(mcp.load_all(self.tmp))}
        self.assertEqual(granted["get_team_absences"], ["contoso-assistant", "contoso-coder"])
        self.assertEqual(granted["get_salary_bands"], ["contoso-assistant"])
        self.assertIn("Summarise the team.", chat_prompt.prompt("contoso-coder", self.tmp))
        self.assertNotIn("Summarise the team.", chat_prompt.prompt("contoso-assistant", self.tmp))

    def test_a_skill_no_agent_lists_brings_no_tools(self) -> None:
        self.add_skill("[contoso-hr:get_team_absences]")
        granted = {t["name"]: t["agents"] for t in mcp.tools(mcp.load_all(self.tmp))}
        self.assertNotIn("contoso-coder", granted["get_team_absences"])

    def test_a_skill_tool_the_agent_can_never_carry_is_rejected(self) -> None:
        self.add_skill("[github:get_me]")  # role developer; contoso-assistant has none, contoso-coder has it
        self.edit(ASSISTANT, "skills: [cite-sources, web-research, absence-summary]",
                  "skills: [cite-sources, web-research, absence-summary, team-view]")
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn("contoso-assistant.yaml: skill team-view: tool get_me needs developer", str(e.exception))

    def test_a_skill_naming_an_unknown_tool_or_listed_by_a_kagent_agent_is_rejected(self) -> None:
        self.add_skill("[contoso-hr:nope]")
        self.edit(CODER, "skills: [web-research]", "skills: [web-research, team-view]")
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn("server contoso-hr has no tool 'nope'", str(e.exception))
        self.setUp()
        self.inventory_rejects("agent jira-digest: field skills has no description",
                               "    risk: minimal\n", "    risk: minimal\n    skills: [cite-sources]\n")

    def test_agent_data_class_follows_its_tools(self) -> None:
        servers = mcp.load_all(self.tmp)
        self.assertEqual(mcp.data_class(servers, "contoso-assistant", mcp.load_inventory(self.tmp)["agents"]), "confidential")  # contoso-hr
        self.edit(ASSISTANT, "tools: [atlassian, contoso-hr:get_team_absences, contoso-hr:get_salary_bands, web-search, workflows:request_leave, workflows:my_runs]",
                  "tools: [atlassian, web-search]")
        self.edit(ASSISTANT, "skills: [cite-sources, web-research, absence-summary]", "skills: [cite-sources, web-research]")
        self.assertEqual(mcp.data_class(mcp.load_all(self.tmp), "contoso-assistant", mcp.load_inventory(self.tmp)["agents"]), "internal")
        self.assertRegex(mcp.outputs(mcp.load_all(self.tmp), self.tmp)["platform/catalog/README.md"],
                         r"\| \[`contoso-assistant`\].* \| internal \| `lab/contoso-assistant` \|")


if __name__ == "__main__":
    unittest.main()
