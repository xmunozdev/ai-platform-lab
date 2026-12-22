"""platform/catalog/mcp.py (ADR 0027): generated files are fresh, and the generator rejects unsafe entries.

Run: python3 -m unittest discover -s platform/catalog/tests -p 'test_*.py'
"""
import datetime
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("catalog_mcp", ROOT / "platform/catalog" / "mcp.py")
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)
import sys
sys.path.insert(0, str(ROOT / "platform/catalog"))
import chat_prompt  # noqa: E402
HR = (ROOT / "tenants/contoso/tools/contoso-hr.yaml").read_text()
TOOL = "  - {name: get_my_absences, access: read, flow: [private]}\n"
ROLES = "tenants/contoso/roles.yaml"


class McpCatalogTests(unittest.TestCase):
    def setUp(self):
        # A copy of everything the generator reads and writes, so a test can break it.
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ("platform/catalog", "tenants/contoso", mcp.MANIFESTS,
                  "platform/experience/hub-portal/manifests"):
            shutil.copytree(ROOT / d, self.tmp / d)

    def edit(self, rel, old, new):
        p = self.tmp / rel
        self.assertIn(old, p.read_text())
        p.write_text(p.read_text().replace(old, new, 1))

    def rejects(self, want, rel="tenants/contoso/tools/contoso-hr.yaml", old=TOOL, new=TOOL):
        self.edit(rel, old, new)
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn(want, str(e.exception))

    def test_generated_files_are_fresh(self):
        out = subprocess.run(["python3", str(ROOT / "platform/catalog/mcp.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_hand_edit_is_stale(self):
        self.assertEqual(mcp.stale(self.tmp), [])
        self.edit(f"{mcp.MANIFESTS}/tool-allowlist.yaml", '"hr", "finance"', '"hr", "finance", "employee"')
        self.edit("platform/catalog/README.md", "`cite-sources`, `web-research`, `absence-summary` |", "`cite-sources` |")
        self.assertEqual(mcp.stale(self.tmp), [f"{mcp.MANIFESTS}/tool-allowlist.yaml", "platform/catalog/README.md"])

    def test_catalog_edit_without_rerun_is_stale(self):
        self.edit(ROLES, "    groups: [finance]\n", "    groups: [finance, auditors]\n")
        self.assertIn(f"{mcp.MANIFESTS}/tool-allowlist.yaml", mcp.stale(self.tmp))
        self.assertIn(mcp.PORTAL, mcp.stale(self.tmp))

    def test_rejects_a_field_without_a_description(self):
        # Control: the documented catalog loads.
        mcp.load_all(self.tmp)
        mcp.load_inventory(self.tmp)
        self.rejects("field tools.note has no description in platform/catalog/schema.yaml",
                     new=TOOL.replace("}", ", note: x}"))
        self.edit("tenants/contoso/agents/inventory.yaml", "    risk: minimal\n", "    risk: minimal\n    retired: false\n")
        with self.assertRaisesRegex(mcp.CatalogError, "field retired has no description"):
            mcp.load_inventory(self.tmp)

    def test_rejects_an_agent_front_matter_field_without_a_description(self):
        self.edit("tenants/contoso/agents/contoso-coder.md", "mode: primary\n", "mode: primary\ncolor: blue\n")
        with self.assertRaisesRegex(mcp.CatalogError, "contoso-coder.md: field color has no description"):
            mcp.load_inventory(self.tmp)

    def test_rejects_tool_without_role(self):
        self.edit(ROLES, "get_my_absences, ", "")
        with self.assertRaisesRegex(mcp.CatalogError, "contoso-hr.yaml: tool get_my_absences: no role in tenants/contoso/roles.yaml grants it"):
            mcp.load_all(self.tmp)
        self.setUp()
        self.edit(ROLES, "get_my_absences, ", "get_my_absences, no_such_tool, ")
        with self.assertRaisesRegex(mcp.CatalogError, "role employee: no such tool no_such_tool"):
            mcp.load_all(self.tmp)
        self.setUp()
        self.edit(ROLES, "    groups: [finance]\n", "    groups: []\n")
        with self.assertRaisesRegex(mcp.CatalogError, "role finance-analyst: needs groups"):
            mcp.load_all(self.tmp)

    def test_a_role_only_in_roles_yaml_grants_its_groups_the_tool_without_a_realm_role(self):
        self.edit(ROLES, "  finance-analyst:\n    groups: [finance]\n", "  finance-analyst:\n    groups: [finance, auditors]\n")
        rule = "\n".join(mcp.allowlist(mcp.load_all(self.tmp)))
        self.assertIn('g in ["hr", "finance", "auditors"]', rule)

    def test_rejects_write_tool(self):
        self.rejects("contoso-hr.yaml: tool get_my_absences: access write: only", new=TOOL.replace("read", "write"))
        self.setUp()
        # A listed write tool, but not on a linkedAccount server.
        self.rejects("contoso-hr.yaml: tool create_branch: access write: only",
                     new=TOOL + TOOL.replace("get_my_absences", "create_branch").replace("read", "write"))
        self.setUp()
        self.rejects("contoso-hr.yaml: tool updateAbsence: write tool",
                     new=TOOL + TOOL.replace("get_my_absences", "updateAbsence"))

    def test_every_tool_says_what_it_does_to_a_run(self):
        for new, want in ((TOOL.replace(", flow: [private]", ""), "flow must list one or more of"),
                          (TOOL.replace("[private]", "[secret]"), "flow must list one or more of"),
                          (TOOL.replace("[private]", "[egress]"), "a read tool's result is untrusted, private or both")):
            self.rejects(want, new=new)
            self.edit("tenants/contoso/tools/contoso-hr.yaml", new, TOOL)
        self.rejects("a write tool is egress", rel="tenants/contoso/tools/github.yaml", old="create_branch, access: write, flow: [egress]",
                     new="create_branch, access: write, flow: [private]")

    def test_a_tool_only_the_runners_role_holds_is_nobodys_own(self):
        self.edit("tenants/contoso/tools/contoso-hr.yaml", TOOL, TOOL + TOOL.replace("get_my_absences", "runner_only"))
        self.edit(ROLES, "  workflow-runner:\n    realmRoles: [workflow-runner]\n    tools: [", "  workflow-runner:\n    realmRoles: [workflow-runner]\n    tools: [runner_only, ")
        servers = mcp.load_all(self.tmp)
        self.assertNotIn("runner_only", {t["name"] for t in mcp.own_tools(servers)})
        self.assertIn('mcp.tool.name in ["runner_only"]', "\n".join(mcp.allowlist(servers)))
        self.setUp()
        self.edit(ROLES, "realmRoles: [workflow-runner]", "realmRoles: [workflow-runner, workflow-x]")
        with self.assertRaisesRegex(mcp.CatalogError, "role workflow-runner: a timer runs as the runner's role workflow-runner"):
            mcp.load_all(self.tmp)

    def test_no_user_holds_a_workflow_role(self):
        realm = json.loads((ROOT / "platform/identity/keycloak/manifests/realms/contoso.json").read_text())
        holders = [u["username"] for u in realm["users"] if any(r.startswith(mcp.WORKFLOW_ROLE) for r in u.get("realmRoles", []))
                   and not u["username"].startswith("service-account-")]
        mapped = [m["client"] for m in realm["scopeMappings"] if any(r.startswith(mcp.WORKFLOW_ROLE) for r in m["roles"])]
        self.assertEqual((holders, mapped), ([], ["lab-gateway-exchange", "workflows"]))  # the exchange, and the runner itself

    def test_rejects_tool_on_two_servers(self):
        self.rejects("contoso-hr.yaml: tool getJiraIssue: also on tenants/contoso/tools/atlassian-rovo.yaml",
                     new=TOOL + TOOL.replace("get_my_absences", "getJiraIssue"))

    def test_rejects_inline_credential(self):
        self.rejects("contoso-hr.yaml: inline credential at auth.headers",
                     old="  obo: {audience: contoso-hr}\n",
                     new="  obo: {audience: contoso-hr}\n  headers: {Authorization: x}\n")
        self.setUp()
        self.rejects("atlassian-rovo.yaml: inline credential at auth.secret.key",
                     rel="tenants/contoso/tools/atlassian-rovo.yaml", old="key: authorization}",
                     new="key: 'Basic ZmFrZTpmYWtl'}")
        self.setUp()
        self.rejects("atlassian-rovo.yaml: inline credential at token", rel="tenants/contoso/tools/atlassian-rovo.yaml",
                     old="tenantBinding: true\n", new="tenantBinding: true\ntoken: fake\n")

    def test_auth_none_only_for_public_data(self):
        self.rejects("contoso-hr.yaml: auth: none needs dataClass: public (got 'confidential')",
                     old="auth:\n  obo: {audience: contoso-hr}\n", new="auth: none\n")
        self.setUp()
        self.rejects("auth must be", old="auth:\n  obo: {audience: contoso-hr}\n", new="auth: anonymous\n")

    def test_auth_none_server_gets_no_credential(self):
        servers = mcp.load_all(ROOT)
        ws = [s for s in servers if s["auth"] == "none"]
        self.assertIn("web-search", [s["target"] for s in ws])
        for s in ws:
            target = mcp.targets([s])
            self.assertFalse(any("auth" in l or "secretRef" in l for l in target), target)
            self.assertEqual([], mcp.exchanges([s]))

    def test_obo_server_gets_an_exchange_and_skips_tenant_binding(self):
        servers = mcp.load_all(ROOT)
        self.assertEqual(["lab-mcp-contoso-hr-exchange", "lab-mcp-workflows-exchange"],
                         [l.split("name: ")[1].rstrip("}") for l in mcp.exchanges(servers) if l.startswith("metadata")])
        tenant = "\n".join(mcp.guardrails(servers)).split("# Set cloudId")[1]
        self.assertIn("'get_salary_bands'", tenant)
        self.assertNotIn("getJiraIssue", tenant)

    def test_write_tools_are_rejected_off_coder_branches(self):
        guard = "\n".join(mcp.guardrails(mcp.load_all(ROOT))).split("# Set cloudId")[0]
        self.assertIn("reject: writes go only to branches starting with coder/", guard)
        self.assertIn("mcp.params.arguments.head.startsWith('coder/')", guard)  # create_pull_request
        self.assertIn("mcp.params.arguments.branch.startsWith('coder/')", guard)
        self.assertIn("reject: writes under .github/ are not allowed", guard)


    def inventory_rejects(self, want, old, new):
        self.edit(mcp.INVENTORY, old, new)
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        self.assertIn(want, str(e.exception))

    def test_inventory_rejects_missing_owner_or_unknown_tier(self):
        self.inventory_rejects("skill web-research: needs exactly owner, tier",
                               "web-research: {owner: ai-platform, tier: internal}", "web-research: {tier: internal}")
        self.setUp()
        self.inventory_rejects("agent contoso-assistant: tier 'gold'", "    tier: internal\n    purpose: Read-only",
                               "    tier: gold\n    purpose: Read-only")

    def first_line(self, field):
        """The inventory's first `<field>: …` line (contoso-assistant's), whatever its value."""
        return re.search(rf"^    {field}: .*\n", (self.tmp / mcp.INVENTORY).read_text(), re.M).group(0)

    def test_inventory_rejects_agent_without_ai_act_field_or_with_unknown_value(self):
        for field in ("purpose", "risk", "oversight", "reviewed"):
            self.setUp()
            self.inventory_rejects("agent contoso-assistant: needs exactly", self.first_line(field), "")
        for field, value, want in (("purpose", "''", "no purpose"), ("risk", "unacceptable", "risk 'unacceptable' not in"),
                                   ("oversight", "sometimes", "oversight 'sometimes' not in"),
                                   ("reviewed", "last spring", "reviewed 'last spring' is not a YYYY-MM-DD date")):
            self.setUp()
            self.inventory_rejects(f"agent contoso-assistant: {want}", self.first_line(field), f"    {field}: {value}\n")

    def test_review_older_than_180_days_is_overdue_naming_the_agent(self):
        self.edit(mcp.INVENTORY, self.first_line("reviewed"), "    reviewed: 2026-01-01\n")
        late = lambda today: [l for l in mcp.overdue(self.tmp, today) if "contoso-assistant" in l]
        self.assertEqual([], late(datetime.date(2026, 6, 30)))  # 180 days
        self.assertEqual(["agent contoso-assistant: reviewed 2026-01-01, over 180 days ago: review its purpose, "
                          "risk and oversight in tenants/contoso/agents/inventory.yaml"], late(datetime.date(2026, 7, 1)))

    def test_portal_and_readme_show_the_ai_act_fields(self):
        inv = mcp.load_inventory(self.tmp)["agents"]
        out = mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        portal = json.loads(out[mcp.PORTAL])["agents"]
        for name, e in inv.items():
            fields = (e["purpose"], e["risk"], e["oversight"], str(e["reviewed"]))
            self.assertEqual(fields, tuple(portal[name][k] for k in ("purpose", "risk", "oversight", "reviewed")))
            self.assertIn(f"| {fields[0]} | {e['owner']} | {e['tier']} | {' | '.join(fields[1:])} |", out["platform/catalog/README.md"])

    def test_inventory_rejects_agent_or_skill_without_entry(self):
        self.inventory_rejects("skill cite-sources has no entry", "  cite-sources: {owner: ai-platform, tier: internal}\n", "")
        self.setUp()
        (self.tmp / "tenants/contoso/agents/scout.md").write_text("---\ndescription: x\n---\nx\n")
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        self.assertIn("agent scout has no entry", str(e.exception))

    def test_kagent_agent_gets_its_tools_in_its_manifest(self):
        self.edit(mcp.INVENTORY, "tools: [atlassian:searchJiraIssuesUsingJql, atlassian:getJiraIssue]",
                  "tools: [atlassian:searchJiraIssuesUsingJql]")
        agent = mcp.outputs(mcp.load_all(self.tmp), self.tmp)["tenants/contoso/agents/jira-digest/manifests/agent.yaml"]
        self.assertIn("- searchJiraIssuesUsingJql\n", agent)
        self.assertNotIn("- getJiraIssue\n", agent)
        self.setUp()
        self.inventory_rejects("agent jira-digest: no kagent Agent jira-digest in platform/x.yaml",
                               "manifest: tenants/contoso/agents/jira-digest/manifests/agent.yaml", "manifest: platform/x.yaml")

    def test_an_agent_lists_servers_or_single_tools_and_changes_no_other_agent(self):
        def granted():
            return {t["name"]: sorted(t["agents"]) for t in mcp.tools(mcp.load_all(self.tmp))}
        before = granted()
        self.assertEqual(before["get_salary_bands"], ["contoso-assistant"])
        self.edit(mcp.INVENTORY, "tools: [github, penpot, web-search]", "tools: [github, penpot, web-search, contoso-hr:get_salary_bands]")
        after = granted()
        self.assertEqual(after["get_salary_bands"], ["contoso-assistant", "contoso-coder"])
        self.assertEqual({k: v for k, v in after.items() if k != "get_salary_bands"},
                         {k: v for k, v in before.items() if k != "get_salary_bands"})

    def test_an_unknown_server_or_tool_in_an_agents_tools_is_rejected(self):
        self.inventory_rejects("tools: 'contoso-hrr:get_team_absences': no server 'contoso-hrr'", "tools: [atlassian, contoso-hr:get_team_absences,",
                               "tools: [atlassian, contoso-hrr:get_team_absences,")
        self.setUp()
        self.inventory_rejects("tools: 'github:get_meh': server github has no tool 'get_meh'", "tools: [github, penpot, web-search]",
                               "tools: [github:get_meh, penpot, web-search]")

    def test_a_linked_account_tool_no_agent_has_is_rejected(self):
        self.inventory_rejects("auth linkedAccount needs an agent with it", "tools: [github, penpot, web-search]",
                               "tools: [github:create_branch, penpot, web-search]")

    def test_a_service_tool_no_agent_has_is_rejected(self):
        self.inventory_rejects("auth service needs an agent with it", "tools: [github, penpot, web-search]", "tools: [github, web-search]")

    def test_a_service_server_is_called_only_by_the_agents_listing_it(self):
        servers = mcp.load_all(self.tmp)
        rule = "\n".join(mcp.allowlist(servers, hosted=["contoso-assistant", "contoso-coder"]))
        self.assertIn('"list_designs",', rule)
        self.assertIn('jwt.azp in ["contoso-coder"]', rule.split('"get_design_tokens"')[1].split("- |-")[0])
        self.assertNotIn("list_designs", [t["name"] for t in mcp.own_tools(servers)])

    def add_skill(self, tools, name="team-view"):
        d = self.tmp / "tenants/contoso/agents/skills" / name
        d.mkdir()
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Team view\ntools: {tools}\n---\nSummarise the team.\n")
        self.edit(mcp.INVENTORY, "skills:\n  cite-sources", f"skills:\n  {name}: {{owner: hr-platform, tier: internal}}\n  cite-sources")

    def test_agent_skills_come_from_the_inventory(self):
        self.assertEqual(mcp.agent_skills(self.tmp, "contoso-assistant"), ["cite-sources", "web-research", "absence-summary"])
        self.edit(mcp.INVENTORY, "skills: [cite-sources, web-research, absence-summary]", "skills: [cite-sources]")
        self.assertEqual(mcp.agent_skills(self.tmp, "contoso-assistant"), ["cite-sources"])
        self.assertIn("platform/catalog/README.md", mcp.stale(self.tmp))

    def test_a_skill_added_with_files_gives_its_text_and_tools_to_the_agents_listing_it(self):
        self.add_skill("[contoso-hr:get_team_absences]")
        self.edit(mcp.INVENTORY, "skills: [web-research]", "skills: [web-research, team-view]")
        granted = {t["name"]: t["agents"] for t in mcp.tools(mcp.load_all(self.tmp))}
        self.assertEqual(granted["get_team_absences"], ["contoso-assistant", "contoso-coder"])
        self.assertEqual(granted["get_salary_bands"], ["contoso-assistant"])
        self.assertIn("Summarise the team.", chat_prompt.prompt("contoso-coder", self.tmp))
        self.assertNotIn("Summarise the team.", chat_prompt.prompt("contoso-assistant", self.tmp))

    def test_a_skill_no_agent_lists_brings_no_tools(self):
        self.add_skill("[contoso-hr:get_team_absences]")
        granted = {t["name"]: t["agents"] for t in mcp.tools(mcp.load_all(self.tmp))}
        self.assertNotIn("contoso-coder", granted["get_team_absences"])

    def test_a_skill_tool_the_agent_can_never_carry_is_rejected(self):
        self.add_skill("[github:get_me]")  # role developer; contoso-assistant has none, contoso-coder has it
        self.edit(mcp.INVENTORY, "skills: [cite-sources, web-research, absence-summary]",
                  "skills: [cite-sources, web-research, absence-summary, team-view]")
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn("agent contoso-assistant: skill team-view: tool get_me needs developer", str(e.exception))

    def test_a_skill_naming_an_unknown_tool_or_listed_by_a_kagent_agent_is_rejected(self):
        self.add_skill("[contoso-hr:nope]")
        self.edit(mcp.INVENTORY, "skills: [web-research]", "skills: [web-research, team-view]")
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn("server contoso-hr has no tool 'nope'", str(e.exception))
        self.setUp()
        self.inventory_rejects("agent jira-digest: skills need a hosted agent",
                               "    risk: minimal\n", "    risk: minimal\n    skills: [cite-sources]\n")

    def test_agent_data_class_follows_its_tools(self):
        servers = mcp.load_all(self.tmp)
        self.assertEqual(mcp.data_class(servers, "contoso-assistant"), "confidential")  # contoso-hr
        self.edit(mcp.INVENTORY, "tools: [atlassian, contoso-hr:get_team_absences, contoso-hr:get_salary_bands, web-search]",
                  "tools: [atlassian, web-search]")
        self.edit(mcp.INVENTORY, "skills: [cite-sources, web-research, absence-summary]", "skills: [cite-sources, web-research]")
        self.assertEqual(mcp.data_class(mcp.load_all(self.tmp), "contoso-assistant"), "internal")
        self.assertRegex(mcp.outputs(mcp.load_all(self.tmp), self.tmp)["platform/catalog/README.md"],
                         r"\| \[`contoso-assistant`\].* \| internal \| `lab/contoso-assistant` \|")


if __name__ == "__main__":
    unittest.main()
