"""catalog/mcp.py (ADR 0027): generated files are fresh, and the generator rejects unsafe entries.

Run: python3 -m unittest discover -s catalog/tests -p 'test_*.py'
"""
import importlib.util
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("catalog_mcp", ROOT / "catalog" / "mcp.py")
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)
HR = (ROOT / "catalog/mcp/contoso-hr.yaml").read_text()
TOOL = "  - {name: get_my_absences, access: read, roles: [employee], agents: [contoso-assistant]}\n"


class McpCatalogTests(unittest.TestCase):
    def setUp(self):
        # A copy of everything the generator reads and writes, so a test can break it.
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ("catalog/mcp", "catalog/agents", "catalog/skills", mcp.MANIFESTS, "platform/jira-digest/manifests",
                  "platform/hub-portal/manifests"):
            shutil.copytree(ROOT / d, self.tmp / d)
        for f in ("catalog/README.md", mcp.INVENTORY):
            shutil.copy(ROOT / f, self.tmp / f)

    def edit(self, rel, old, new):
        p = self.tmp / rel
        self.assertIn(old, p.read_text())
        p.write_text(p.read_text().replace(old, new, 1))

    def rejects(self, want, rel="catalog/mcp/contoso-hr.yaml", old=TOOL, new=TOOL):
        self.edit(rel, old, new)
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.load_all(self.tmp)
        self.assertIn(want, str(e.exception))

    def test_generated_files_are_fresh(self):
        out = subprocess.run(["python3", str(ROOT / "catalog/mcp.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_hand_edit_is_stale(self):
        self.assertEqual(mcp.stale(self.tmp), [])
        self.edit(f"{mcp.MANIFESTS}/tool-allowlist.yaml", '"hr", "finance"', '"hr", "finance", "employee"')
        self.edit("catalog/agents/contoso-assistant.md", "  lab-tools_get_salary_bands: allow\n",
                  "  lab-tools_get_salary_bands: allow\n  lab-tools_createJiraIssue: allow\n")
        self.assertEqual(mcp.stale(self.tmp), [f"{mcp.MANIFESTS}/tool-allowlist.yaml",
                                               "catalog/agents/contoso-assistant.md"])

    def test_catalog_edit_without_rerun_is_stale(self):
        self.edit("catalog/mcp/contoso-hr.yaml", "roles: [hr, finance]", "roles: [hr]")
        self.assertIn(f"{mcp.MANIFESTS}/tool-allowlist.yaml", mcp.stale(self.tmp))
        self.assertIn(mcp.PORTAL, mcp.stale(self.tmp))

    def test_rejects_tool_without_role(self):
        self.rejects("contoso-hr.yaml: tool get_my_absences: no role", new=TOOL.replace("[employee]", "[]"))
        self.setUp()
        self.rejects("contoso-hr.yaml: tool get_my_absences: no role", new=TOOL.replace(" roles: [employee],", ""))

    def test_rejects_write_tool(self):
        self.rejects("contoso-hr.yaml: tool get_my_absences: write tool", new=TOOL.replace("read", "write"))
        self.setUp()
        self.rejects("contoso-hr.yaml: tool updateAbsence: write tool",
                     new=TOOL + TOOL.replace("get_my_absences", "updateAbsence"))

    def test_rejects_tool_on_two_servers(self):
        self.rejects("contoso-hr.yaml: tool getJiraIssue: also on catalog/mcp/atlassian-rovo.yaml",
                     new=TOOL + TOOL.replace("get_my_absences", "getJiraIssue"))

    def test_rejects_inline_credential(self):
        self.rejects("contoso-hr.yaml: inline credential at auth.headers",
                     old="  obo: {audience: contoso-hr}\n",
                     new="  obo: {audience: contoso-hr}\n  headers: {Authorization: x}\n")
        self.setUp()
        self.rejects("atlassian-rovo.yaml: inline credential at auth.secret.key",
                     rel="catalog/mcp/atlassian-rovo.yaml", old="key: authorization}",
                     new="key: 'Basic ZmFrZTpmYWtl'}")
        self.setUp()
        self.rejects("atlassian-rovo.yaml: inline credential at token", rel="catalog/mcp/atlassian-rovo.yaml",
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
        self.assertEqual(["lab-mcp-contoso-hr-exchange"],
                         [l.split("name: ")[1].rstrip("}") for l in mcp.exchanges(servers) if l.startswith("metadata")])
        self.assertIn("'get_salary_bands'", mcp.unbound(servers)[1])
        self.assertNotIn("getJiraIssue", mcp.unbound(servers)[1])


    def inventory_rejects(self, want, old, new):
        self.edit(mcp.INVENTORY, old, new)
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        self.assertIn(want, str(e.exception))

    def test_inventory_rejects_missing_owner_or_unknown_tier(self):
        self.inventory_rejects("skill web-research: needs exactly owner and tier",
                               "web-research: {owner: ai-platform, tier: internal}", "web-research: {tier: internal}")
        self.setUp()
        self.inventory_rejects("agent contoso-assistant: tier 'gold'", "assistant: {owner: ai-platform, tier: internal}",
                               "assistant: {owner: ai-platform, tier: gold}")

    def test_inventory_rejects_agent_or_skill_without_entry(self):
        self.inventory_rejects("skill cite-sources has no entry", "  cite-sources: {owner: ai-platform, tier: internal}\n", "")
        self.setUp()
        (self.tmp / "catalog/agents/scout.md").write_text("---\ndescription: x\n---\nx\n")
        with self.assertRaises(mcp.CatalogError) as e:
            mcp.outputs(mcp.load_all(self.tmp), self.tmp)
        self.assertIn("agent scout has no entry", str(e.exception))

    def test_kagent_agent_gets_its_tools_in_its_manifest(self):
        self.edit("catalog/mcp/atlassian-rovo.yaml", "{name: getJiraIssue, access: read, roles: [employee, agent-jira-digest], "
                  "agents: [contoso-assistant, jira-digest]}", "{name: getJiraIssue, access: read, roles: [employee, "
                  "agent-jira-digest], agents: [contoso-assistant]}")
        agent = mcp.outputs(mcp.load_all(self.tmp), self.tmp)["platform/jira-digest/manifests/agent.yaml"]
        self.assertIn("- searchJiraIssuesUsingJql\n", agent)
        self.assertNotIn("- getJiraIssue\n", agent)
        self.setUp()
        self.inventory_rejects("agent jira-digest: no kagent Agent jira-digest in platform/x.yaml",
                               "manifest: platform/jira-digest/manifests/agent.yaml", "manifest: platform/x.yaml")

    def test_agent_data_class_follows_its_tools(self):
        servers = mcp.load_all(self.tmp)
        self.assertEqual(mcp.data_class(servers, "contoso-assistant"), "confidential")  # contoso-hr
        hr = (self.tmp / "catalog/mcp/contoso-hr.yaml").read_text().replace("agents: [contoso-assistant]", "agents: []")
        (self.tmp / "catalog/mcp/contoso-hr.yaml").write_text(hr)
        self.assertEqual(mcp.data_class(mcp.load_all(self.tmp), "contoso-assistant"), "internal")
        self.assertIn("| [`contoso-assistant`](agents/contoso-assistant.md) | ai-platform | internal | internal |",
                      mcp.outputs(mcp.load_all(self.tmp), self.tmp)["catalog/README.md"])


if __name__ == "__main__":
    unittest.main()
