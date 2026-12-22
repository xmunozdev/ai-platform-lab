"""platform/catalog/hosted.py (ADR 0035): hosted agents' files are fresh, and an inventory entry is enough
for another agent's Deployment, gateway model and Keycloak client.

Run: python3 -m unittest discover -s platform/catalog/tests -p 'test_*.py'
"""
import importlib.util
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("catalog_hosted", ROOT / "platform/catalog" / "hosted.py")
hosted = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosted)
mcp = sys.modules["mcp"]
KEYCLOAK = ["platform/identity/keycloak/manifests/realms", "platform/identity/keycloak/manifests/keycloak.yaml",
            "platform/identity/keycloak/manifests/realm-reconcile.yaml", "platform/identity/keycloak/check-secrets.sh",
            "platform/identity/keycloak/e2e/secrets.yaml", hosted.MODELS,
            hosted.CHAT_MODELS]
ENTRY = """  hr-helper:
    owner: hr-platform
    tier: internal
    purpose: Answers HR policy questions
    tools: [contoso-hr:get_my_absences]
    risk: limited
    oversight: human-in-the-loop
    reviewed: 2026-12-11
    hosted: {model: fast, maxToolCalls: 3}
"""


class HostedAgentsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ["platform/catalog", "tenants/contoso", hosted.COMPONENT] + KEYCLOAK:
            (self.tmp / d).parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if (ROOT / d).is_dir() else shutil.copy)(ROOT / d, self.tmp / d)

    def write(self, rel, text):
        (self.tmp / rel).write_text(text)

    def add_agent(self, entry=ENTRY, prompt=True, role="employee"):
        roles = (self.tmp / mcp.ROLES).read_text()
        head = "    agents: [contoso-assistant]\n" if role == "employee" else "    agents: [contoso-coder, github-issuer]\n"
        self.write(mcp.ROLES, roles.replace(head, head.replace("]", ", hr-helper]"), 1))
        self.write("tenants/contoso/agents/hr-helper.md", "---\ndescription: HR helper\nmode: primary\nmodel: lab/hr-helper\n---\n")
        if prompt:
            self.write("tenants/contoso/agents/prompts/hr-helper.md", "You answer HR policy questions.\n")
        inv = (self.tmp / mcp.INVENTORY).read_text()
        self.write(mcp.INVENTORY, inv.replace("  jira-digest:\n", entry + "  jira-digest:\n", 1))

    def generate(self):
        for p, text in hosted.outputs(self.tmp).items():
            self.write(p, text)

    def test_repo_is_fresh(self):
        self.assertEqual(hosted.stale(ROOT), [], "run python3 platform/catalog/hosted.py")

    def test_second_agent_gets_its_manifests_and_client(self):
        before = json.loads((ROOT / hosted.REALM).read_text())
        self.add_agent()
        self.generate()
        docs = {(d["kind"], d["metadata"]["name"]): d
                for d in yaml.safe_load_all((self.tmp / hosted.COMPONENT / "hr-helper.yaml").read_text())}
        dep = docs[("Deployment", "hr-helper")]["spec"]["template"]["spec"]["containers"][0]
        env = {e["name"]: e["value"] for e in dep["env"]}
        self.assertEqual((env["AGENT_NAME"], env["AGENT_MODEL"], env["MAX_TOOL_CALLS"]), ("hr-helper", "fast", "3"))
        self.assertNotIn("CLIENT_SECRET", env)
        pod = docs[("Deployment", "hr-helper")]["spec"]["template"]["spec"]
        self.assertEqual(pod["volumes"][1]["projected"]["sources"][0]["serviceAccountToken"],
                         {"audience": hosted.ISSUER, "expirationSeconds": 600, "path": "token"})
        self.assertEqual(docs[("ServiceAccount", "hr-helper")]["metadata"]["name"], "hr-helper")
        model = docs[("AgentgatewayModel", "hr-helper")]["spec"]
        self.assertEqual(model["policies"]["auth"]["oauthTokenExchange"]["audiences"], ["hr-helper"])
        self.assertIn(("NetworkPolicy", "lab-gateway-to-hr-helper"), docs)
        cat = json.loads((self.tmp / hosted.COMPONENT / "hr-helper.json").read_text())
        self.assertEqual(cat["tools"], ["get_my_absences"])
        self.assertIn("hr-helper.yaml", (self.tmp / hosted.COMPONENT / "kustomization.yaml").read_text())
        realm = json.loads((self.tmp / hosted.REALM).read_text())
        clients = {c["clientId"]: c for c in realm["clients"]}
        self.assertEqual((clients["hr-helper"]["clientAuthenticatorType"], "secret" in clients["hr-helper"]),
                         ("federated-jwt", False))
        self.assertEqual({k: v for k, v in clients["hr-helper"]["attributes"].items() if k.startswith("jwt.")},
                         {"jwt.credential.issuer": "kubernetes", "jwt.credential.sub": "system:serviceaccount:agents:hr-helper"})
        self.assertEqual(clients["hr-helper"]["attributes"]["external.token.enabled"], "false")
        self.assertNotIn("LINKED_ACCOUNT", env)
        self.assertIn("audience hr-helper", [m["name"] for m in clients["lab-gateway-exchange"]["protocolMappers"]])
        self.assertIn("hr-helper", [m["client"] for m in realm["scopeMappings"]])
        self.assertEqual(clients["contoso-assistant"],
                         next(c for c in before["clients"] if c["clientId"] == "contoso-assistant"))
        for rel in ("platform/identity/keycloak/manifests/keycloak.yaml", "platform/identity/keycloak/manifests/realm-reconcile.yaml",
                    "platform/identity/keycloak/check-secrets.sh", "platform/identity/keycloak/e2e/secrets.yaml"):
            self.assertNotIn("hr-helper", (self.tmp / rel).read_text().lower().replace("_", "-"), rel)
        self.assertEqual(hosted.stale(self.tmp), [])

    def test_agents_own_calls_may_use_the_aliases(self):
        self.add_agent()
        self.generate()
        rules = [m["spec"]["policies"]["authorization"]["policy"]["matchExpressions"]
                 for m in yaml.safe_load_all((self.tmp / hosted.MODELS).read_text()) if "provider" in m["spec"]]
        self.assertEqual(len(rules), 6)
        for r in rules:
            self.assertIn('"contoso-assistant", "contoso-coder", "github-issuer", "hr-helper", "eval-ci-employee"', r[0])
        self.write(hosted.MODELS, (ROOT / hosted.MODELS).read_text())
        self.assertEqual(hosted.stale(self.tmp), [hosted.MODELS])

    def test_linked_account_allows_only_that_agents_client_its_stored_tokens(self):
        self.add_agent(ENTRY.replace("maxToolCalls: 3}", "maxToolCalls: 3, linkedAccount: github}"))
        self.generate()
        dep = next(d for d in yaml.safe_load_all((self.tmp / hosted.COMPONENT / "hr-helper.yaml").read_text())
                   if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        env = {e["name"]: e.get("value") for e in dep["env"]}
        self.assertEqual(env["LINKED_ACCOUNT"], "github")
        self.assertEqual(env["LINK_ANSWER"], "Link GitHub: " + hosted.LINKED_ACCOUNTS_URL)
        attrs = {c["clientId"]: c["attributes"] for c in json.loads((self.tmp / hosted.REALM).read_text())["clients"]
                 if "external.token.enabled" in c.get("attributes", {})}
        self.assertEqual((attrs["hr-helper"]["external.token.enabled"], attrs["hr-helper"]["external.token.idp"]),
                         ("true", "github"))
        self.assertEqual(attrs["contoso-assistant"]["external.token.enabled"], "false")

    def test_removed_agent_keeps_its_client_in_the_realm(self):
        # The reconcile Job never deletes a client: the owner does, in the file and in Keycloak.
        self.add_agent()
        self.generate()
        self.write(mcp.INVENTORY, (ROOT / mcp.INVENTORY).read_text())
        self.write(mcp.ROLES, (ROOT / mcp.ROLES).read_text())
        for f in ("hr-helper.md", "prompts/hr-helper.md"):
            (self.tmp / "tenants/contoso/agents" / f).unlink()
        for f in ("hr-helper.yaml", "hr-helper.json"):
            (self.tmp / hosted.COMPONENT / f).unlink()
        self.generate()
        self.assertIn("hr-helper", [c["clientId"] for c in json.loads((self.tmp / hosted.REALM).read_text())["clients"]])
        self.assertNotIn("hr-helper", (self.tmp / hosted.COMPONENT / "kustomization.yaml").read_text())

    def test_prompt_cap_matches_inventory(self):
        self.add_agent()
        self.write("tenants/contoso/agents/prompts/hr-helper.md", "You answer HR policy questions. You have 5 tool calls.\n")
        with self.assertRaisesRegex(mcp.CatalogError, "says 5 tool calls"):
            hosted.outputs(self.tmp)

    def test_hand_edited_or_orphaned_file_is_stale(self):
        p = self.tmp / hosted.COMPONENT / "contoso-assistant.yaml"
        p.write_text(p.read_text().replace("cpu: 200m", "cpu: 400m"))
        self.write(f"{hosted.COMPONENT}/old-agent.yaml", "kind: List\n")
        self.assertEqual(hosted.stale(self.tmp), [f"{hosted.COMPONENT}/contoso-assistant.yaml",
                                                  f"{hosted.COMPONENT}/old-agent.yaml"])

    def test_rejects_bad_entries(self):
        for entry, prompt, want in ((ENTRY.replace("maxToolCalls: 3", "maxToolCalls: 99"), True, "maxToolCalls"),
                                    (ENTRY.replace("model: fast, ", ""), True, "model and maxToolCalls"),
                                    (ENTRY.replace("model: fast", "model: contoso-assistant"), True, "not one of"),
                                    (ENTRY.replace("maxToolCalls: 3}", "maxToolCalls: 3, linkedAccount: gitlab}"), True,
                                     "not an identity provider"),
                                    (ENTRY, False, "no tenants/contoso/agents/prompts/hr-helper.md"),
                                    (ENTRY.replace("contoso-hr:get_my_absences", "github:get_me"), True,
                                     "its github tools need hosted linkedAccount: github")):
            with self.subTest(want=want):
                self.setUp()
                self.add_agent(entry, prompt, "developer" if "github" in entry else "employee")
                with self.assertRaisesRegex(mcp.CatalogError, want):
                    hosted.outputs(self.tmp)

    def test_an_agent_no_role_grants_and_a_grant_naming_no_agent_are_rejected(self):
        self.add_agent()
        self.write(mcp.ROLES, (self.tmp / mcp.ROLES).read_text().replace(", hr-helper]", "]"))
        with self.assertRaisesRegex(mcp.CatalogError, "hr-helper: hosted: no role in tenants/contoso/roles.yaml grants it"):
            hosted.outputs(self.tmp)
        self.setUp()
        self.write(mcp.ROLES, (self.tmp / mcp.ROLES).read_text().replace("[contoso-assistant]", "[contoso-assistant, ghost]"))
        with self.assertRaisesRegex(mcp.CatalogError, "agents: ghost is no hosted agent"):
            hosted.outputs(self.tmp)

    def test_an_agent_calls_another_hosted_agent_as_a_tool_and_only_one_level(self):
        self.add_agent(ENTRY.replace("    hosted:", "    agents: [contoso-coder]\n    hosted:"))
        self.generate()
        cat = json.loads((self.tmp / hosted.COMPONENT / "hr-helper.json").read_text())
        self.assertEqual(cat["agents"], {"contoso-coder": "ask_contoso_coder"})
        self.assertEqual(cat["servers"]["contoso-coder"], ["ask_contoso_coder"])  # a request switches it off like a server
        self.assertNotIn("ask_contoso_coder", cat["tools"])  # /mcp doesn't list it
        rows = {r["id"]: r for r in json.loads((self.tmp / hosted.CHAT_MODELS).read_text())}
        self.assertIn("contoso-coder", rows["hr-helper"]["params"]["model_controls"])
        self.assertEqual(json.loads((self.tmp / hosted.COMPONENT / "contoso-coder.json").read_text())["agents"], {})
        for entry, want in ((ENTRY.replace("    hosted:", "    agents: [hr-helper]\n    hosted:"), "another hosted agent"),
                            (ENTRY.replace("    hosted:", "    agents: [jira-digest]\n    hosted:"), "another hosted agent"),
                            (ENTRY.replace("    hosted:", "    agents: [nobody]\n    hosted:"), "another hosted agent"),
                            (ENTRY.replace("    hosted:", "    agents: []\n    hosted:"), "list of distinct agent names")):
            with self.subTest(want=want):
                self.setUp()
                self.add_agent(entry)
                with self.assertRaisesRegex(mcp.CatalogError, want):
                    hosted.outputs(self.tmp)
        # contoso-assistant calls hr-helper, which itself calls contoso-coder: a chain
        self.setUp()
        self.add_agent(ENTRY.replace("    hosted:", "    agents: [contoso-coder]\n    hosted:"))
        inv = (self.tmp / mcp.INVENTORY).read_text()
        self.write(mcp.INVENTORY, inv.replace("    skills: [cite-sources, web-research, absence-summary]\n    agents: [contoso-coder]",
                                              "    skills: [cite-sources, web-research, absence-summary]\n    agents: [hr-helper]"))
        with self.assertRaisesRegex(mcp.CatalogError, "itself calls agents"):
            hosted.outputs(self.tmp)


if __name__ == "__main__":
    unittest.main()
