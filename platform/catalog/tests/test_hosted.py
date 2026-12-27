"""platform/catalog/hosted.py (ADR 0035): hosted agents' files are fresh, and one agent file is enough
for another agent's Deployment, gateway model and Keycloak client.

Run: python3 -m unittest discover -s platform/catalog/tests -p 'test_*.py'
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "platform/catalog"))
import hosted  # noqa: E402
import mcp  # noqa: E402

KEYCLOAK = ["platform/identity/keycloak/manifests/realms", "platform/identity/keycloak/manifests/keycloak.yaml",
            "platform/identity/keycloak/manifests/realm-reconcile.yaml", "platform/identity/keycloak/check-secrets.sh",
            "platform/identity/keycloak/e2e/secrets.yaml", hosted.MODELS,
            hosted.CHAT_MODELS, "clients/opencode", mcp.MANIFESTS, "platform/experience/hub-portal/manifests"]
AGENT_FILE = "tenants/contoso/agents/hr-helper.yaml"
ENTRY = """owner: hr-platform
tier: internal
purpose: Answers HR policy questions
risk: limited
oversight: human-in-the-loop
reviewed: 2026-12-11
groups: [employee]
model: fast
maxToolCalls: 3
tools: [contoso-hr:get_my_absences]
prompt: |
  You answer HR policy questions.
"""


class HostedAgentsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ["platform/catalog", "tenants/contoso", hosted.COMPONENT] + KEYCLOAK + [f.relative_to(ROOT).as_posix() for f in ROOT.glob("platform/*/*/mcp-server.yaml")]:
            (self.tmp / d).parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if (ROOT / d).is_dir() else shutil.copy)(ROOT / d, self.tmp / d)

    def write(self, rel: str, text: str) -> None:
        (self.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.tmp / rel).write_text(text)

    def add_agent(self, entry: str = ENTRY) -> None:
        self.write(AGENT_FILE, entry)

    def render(self) -> dict[tuple[str, str], Any]:
        """{(kind, name): object} of the component, rendered as Flux does; a ConfigMap's name without its hash."""
        r = subprocess.run(["kubectl", "kustomize", "--load-restrictor", "LoadRestrictionsNone", str(self.tmp / hosted.COMPONENT)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = [d for d in yaml.safe_load_all(r.stdout) if d]
        plain = lambda ref: ref.update(name=re.sub("-[a-z0-9]{10}$", "", ref["name"]))
        for d in out:
            if d["kind"] == "ConfigMap":
                plain(d["metadata"])
            elif d["kind"] == "Deployment":
                plain(next(v for v in d["spec"]["template"]["spec"]["volumes"] if v["name"] == "code")["configMap"])
        docs = {(d["kind"], d["metadata"]["name"]): d for d in out}
        self.assertEqual(len(docs), len(out))
        return docs

    def generate(self) -> None:
        for p, text in {**mcp.outputs(mcp.load_all(self.tmp), self.tmp), **hosted.outputs(self.tmp)}.items():
            self.write(p, text)

    def files(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.tmp)): p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}

    def test_adding_an_agent_is_one_authored_file(self) -> None:
        before = self.files()
        self.add_agent()
        self.assertEqual({p for p, b in self.files().items() if before.get(p) != b}, {AGENT_FILE})
        self.generate()  # no other input is missing or refused
        changed = {p for p, b in self.files().items() if before.get(p) != b}
        written = set(mcp.outputs(mcp.load_all(self.tmp), self.tmp)) | set(hosted.outputs(self.tmp))
        self.assertEqual(changed - written, {AGENT_FILE})
        self.assertLessEqual({f"{hosted.COMPONENT}/hr-helper/kustomization.yaml", "clients/opencode/agents/hr-helper.md", hosted.OPENCODE}, changed)
        self.assertEqual((mcp.stale(self.tmp), hosted.stale(self.tmp)), ([], []))

    def test_opencode_gets_the_agent_and_keeps_its_other_models(self) -> None:
        before = json.loads((self.tmp / hosted.OPENCODE).read_text())
        self.add_agent()
        self.generate()
        after = json.loads((self.tmp / hosted.OPENCODE).read_text())
        self.assertEqual(after["provider"]["lab"]["models"].pop("hr-helper"), {})
        self.assertEqual(after, before)
        (self.tmp / AGENT_FILE).unlink()
        self.assertIn("clients/opencode/agents/hr-helper.md", hosted.stale(self.tmp))
        self.assertEqual(json.loads(hosted.outputs(self.tmp)[hosted.OPENCODE]), before)

    def test_repo_is_fresh(self) -> None:
        self.assertEqual(hosted.stale(ROOT), [], "run python3 platform/catalog/hosted.py")

    def test_second_agent_gets_its_manifests_and_client(self) -> None:
        before = json.loads((ROOT / hosted.AGENT_CLIENTS).read_text())
        self.add_agent()
        self.generate()
        docs = self.render()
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
        self.assertIn("hr-helper", (self.tmp / hosted.COMPONENT / "kustomization.yaml").read_text())
        self.assertEqual((self.tmp / hosted.REALM).read_text(), (ROOT / hosted.REALM).read_text())
        realm = json.loads((self.tmp / hosted.AGENT_CLIENTS).read_text())
        clients = {c["clientId"]: c for c in realm["clients"]}
        self.assertEqual((clients["hr-helper"]["clientAuthenticatorType"], "secret" in clients["hr-helper"]),
                         ("federated-jwt", False))
        self.assertEqual({k: v for k, v in clients["hr-helper"]["attributes"].items() if k.startswith("jwt.")},
                         {"jwt.credential.issuer": "kubernetes", "jwt.credential.sub": "system:serviceaccount:agents:hr-helper"})
        self.assertEqual(clients["hr-helper"]["attributes"]["external.token.enabled"], "false")
        self.assertNotIn("LINKED_ACCOUNT", env)
        self.assertIn("audience hr-helper", [m["name"] for m in realm["protocolMappers"]["lab-gateway-exchange"]])
        self.assertIn("hr-helper", [m["client"] for m in realm["scopeMappings"]])
        self.assertEqual(clients["contoso-assistant"],
                         next(c for c in before["clients"] if c["clientId"] == "contoso-assistant"))
        for rel in ("platform/identity/keycloak/manifests/keycloak.yaml", "platform/identity/keycloak/manifests/realm-reconcile.yaml",
                    "platform/identity/keycloak/check-secrets.sh", "platform/identity/keycloak/e2e/secrets.yaml"):
            self.assertNotIn("hr-helper", (self.tmp / rel).read_text().lower().replace("_", "-"), rel)
        self.assertEqual(hosted.stale(self.tmp), [])

    def test_every_overlay_renders_the_whole_workload_of_its_agent(self) -> None:
        self.add_agent(ENTRY.replace("[employee]", "[employee, developer]"))
        self.write("tenants/contoso/agents/hr2-researcher.yaml", ENTRY)  # a digit, and a last word as long as a hash
        self.generate()
        docs = self.render()
        self.assertNotIn(hosted.BASE, {n for _, n in docs})
        self.assertNotIn(hosted.UNSET, str(docs))
        self.assertNotIn("settings", {n for _, n in docs})  # an overlay's input, never applied
        for name, h in hosted.agents(self.tmp).items():
            want = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(hosted.manifest(name, h))}
            for key, d in want.items():
                got = docs[key]
                if key[0] == "Deployment" and "linkedAccount" in h:
                    env = got["spec"]["template"]["spec"]["containers"][0]["env"]
                    self.assertEqual([e["name"] for e in env[-2:]], ["LINKED_ACCOUNT", "LINK_ANSWER"])
                    del env[-2:]
                if key[0] == "Deployment" and h.get("router"):
                    d["spec"]["template"]["spec"]["containers"][0]["command"][-1] = "/etc/agent/router.py"
                self.assertEqual(got, d, key)
            code = docs[("ConfigMap", name)]
            self.assertEqual((code["metadata"]["namespace"], sorted(code["data"])), ("agents", ["agent.py", "catalog.json"] + ["router.py"] * bool(h.get("router"))))
            self.assertEqual(code["data"]["catalog.json"], hosted.catalog(self.tmp, name))
            lines = hosted.overlay(name, h, self.tmp).splitlines()
            self.assertLessEqual(len(lines), 15, name)

    def test_agents_own_calls_may_use_the_aliases(self) -> None:
        self.add_agent()
        self.generate()
        rules = [m["spec"]["policies"]["authorization"]["policy"]["matchExpressions"]
                 for m in yaml.safe_load_all((self.tmp / hosted.MODELS).read_text()) if "provider" in m["spec"]]
        self.assertEqual(len(rules), 6)
        for r in rules:
            self.assertIn(", ".join(f'"{n}"' for n in [*hosted.agents(self.tmp), "eval-ci-employee"]), r[0])
            self.assertIn('"hr-helper"', r[0])
        self.write(hosted.MODELS, (ROOT / hosted.MODELS).read_text())
        self.assertEqual(hosted.stale(self.tmp), [hosted.MODELS])

    def test_linked_account_allows_only_that_agents_client_its_stored_tokens(self) -> None:
        self.add_agent(ENTRY.replace("maxToolCalls: 3", "maxToolCalls: 3\nlinkedAccount: github"))
        self.generate()
        docs = self.render()
        dep = docs[("Deployment", "hr-helper")]["spec"]["template"]["spec"]["containers"][0]
        env = {e["name"]: e.get("value") for e in dep["env"]}
        self.assertEqual(env["LINKED_ACCOUNT"], "github")
        self.assertEqual(env["LINK_ANSWER"], "Link GitHub: " + hosted.LINKED_ACCOUNTS_URL)
        self.assertNotIn("LINKED_ACCOUNT", str(docs[("Deployment", "contoso-assistant")]))
        attrs = {c["clientId"]: c["attributes"] for c in json.loads((self.tmp / hosted.AGENT_CLIENTS).read_text())["clients"]
                 if "external.token.enabled" in c.get("attributes", {})}
        self.assertEqual((attrs["hr-helper"]["external.token.enabled"], attrs["hr-helper"]["external.token.idp"]),
                         ("true", "github"))
        self.assertEqual(attrs["contoso-assistant"]["external.token.enabled"], "false")

    def test_removed_agent_leaves_no_generated_file_behind(self) -> None:
        # Its client stays in Keycloak: the reconcile Job leaves it alone (test_reconcile.py).
        self.add_agent()
        self.generate()
        (self.tmp / AGENT_FILE).unlink()
        self.assertIn(f"{hosted.COMPONENT}/hr-helper/kustomization.yaml", hosted.stale(self.tmp))
        for f in ("hr-helper/kustomization.yaml", "hr-helper.json"):
            (self.tmp / hosted.COMPONENT / f).unlink()
        self.generate()
        self.assertNotIn("hr-helper", (self.tmp / hosted.AGENT_CLIENTS).read_text())
        self.assertNotIn("hr-helper", (self.tmp / hosted.COMPONENT / "kustomization.yaml").read_text())

    def test_prompt_cap_matches_the_setting(self) -> None:
        self.add_agent(ENTRY + "  You have 5 tool calls.\n")
        with self.assertRaisesRegex(mcp.CatalogError, "says 5 tool calls"):
            hosted.outputs(self.tmp)

    def test_hand_edited_or_orphaned_file_is_stale(self) -> None:
        p = self.tmp / hosted.COMPONENT / "base/agent.yaml"
        p.write_text(p.read_text().replace("cpu: 200m", "cpu: 400m"))
        self.write(f"{hosted.COMPONENT}/old-agent.yaml", "kind: List\n")
        self.assertEqual(hosted.stale(self.tmp), [f"{hosted.COMPONENT}/base/agent.yaml",
                                                  f"{hosted.COMPONENT}/old-agent.yaml"])

    def test_rejects_names_the_generated_manifests_use(self) -> None:
        for name in ("base", "settings", "workflows"):
            path = f"tenants/contoso/agents/{name}.yaml"
            self.write(path, ENTRY)
            with self.assertRaisesRegex(mcp.CatalogError, "pick another", msg=name):
                hosted.agents(self.tmp)
            (self.tmp / path).unlink()

    def test_an_agent_named_like_another_client_of_the_realm_is_refused(self) -> None:
        for name in ("open-webui", *hosted.RESERVED_CLIENTS):
            path = f"tenants/contoso/agents/{name}.yaml"
            self.write(path, ENTRY)
            with self.assertRaisesRegex(mcp.CatalogError, f"{name} is a client or audience of", msg=name):
                hosted.agents(self.tmp)
            (self.tmp / path).unlink()

    def test_rejects_bad_entries(self) -> None:
        for entry, want in ((ENTRY.replace("maxToolCalls: 3", "maxToolCalls: 99"), "maxToolCalls must be 1-20"),
                            (ENTRY.replace("model: fast\n", ""), "needs exactly .*model"),
                            (ENTRY.replace("model: fast", "model: contoso-assistant"), "not one of"),
                            (ENTRY.replace("maxToolCalls: 3", "maxToolCalls: 3\nlinkedAccount: gitlab"), "not an identity provider"),
                            (ENTRY[:ENTRY.index("prompt:")], "needs exactly .*prompt"),
                            (ENTRY.replace("  You answer HR policy questions.\n", ""), "no prompt"),
                            (ENTRY.replace("groups: [employee]\n", ""), "needs exactly .*groups"),
                            (ENTRY.replace("[employee]", "[]"), "groups must list"),
                            (ENTRY.replace("[employee]", "[employes]"), "groups: employes is no group"),
                            (ENTRY.replace("[employee]", "[developer]").replace("contoso-hr:get_my_absences", "github:get_me"),
                             "its github tools need linkedAccount: github"),
                            (ENTRY.replace("[employee]", "[developer]\nlinkedAccount: github").replace("contoso-hr:get_my_absences", "github:get_file_contents"),
                             "tool get_file_contents needs get_me too")):
            with self.subTest(want=want):
                self.setUp()
                self.add_agent(entry)
                with self.assertRaisesRegex(mcp.CatalogError, "hr-helper.yaml: .*" + want):
                    hosted.outputs(self.tmp)

    def test_an_agent_named_like_an_alias_or_a_workflow_is_rejected(self) -> None:
        for name in ("coder", "workflow-x"):
            self.setUp()
            self.write(f"tenants/contoso/agents/{name}.yaml", ENTRY)
            with self.assertRaisesRegex(mcp.CatalogError, f"{name}.yaml: the name is a model alias's"):
                hosted.outputs(self.tmp)

    def test_an_agent_calls_another_hosted_agent_as_a_tool_and_only_one_level(self) -> None:
        self.add_agent(ENTRY.replace("model:", "agents: [contoso-coder]\nmodel:"))
        self.generate()
        cat = json.loads((self.tmp / hosted.COMPONENT / "hr-helper.json").read_text())
        self.assertEqual(cat["agents"], {"contoso-coder": "ask_contoso_coder"})
        self.assertEqual(cat["servers"]["contoso-coder"], ["ask_contoso_coder"])  # a request switches it off like a server
        self.assertNotIn("ask_contoso_coder", cat["tools"])  # /mcp doesn't list it
        rows = {r["id"]: r for r in json.loads((self.tmp / hosted.CHAT_MODELS).read_text())}
        self.assertIn("contoso-coder", rows["hr-helper"]["params"]["model_controls"])
        self.assertEqual(json.loads((self.tmp / hosted.COMPONENT / "contoso-coder.json").read_text())["agents"], {})
        for entry, want in ((ENTRY.replace("model:", "agents: [hr-helper]\nmodel:"), "another hosted agent"),
                            (ENTRY.replace("model:", "agents: [jira-digest]\nmodel:"), "another hosted agent"),
                            (ENTRY.replace("model:", "agents: [nobody]\nmodel:"), "another hosted agent"),
                            (ENTRY.replace("model:", "agents: []\nmodel:"), "list of distinct agent names")):
            with self.subTest(want=want):
                self.setUp()
                self.add_agent(entry)
                with self.assertRaisesRegex(mcp.CatalogError, want):
                    hosted.outputs(self.tmp)
        # contoso-assistant calls hr-helper, which itself calls contoso-coder: a chain
        self.setUp()
        self.add_agent(ENTRY.replace("model:", "agents: [contoso-coder]\nmodel:"))
        assistant = "tenants/contoso/agents/contoso-assistant.yaml"
        self.write(assistant, (self.tmp / assistant).read_text().replace("\nagents: [contoso-coder]\n", "\nagents: [hr-helper]\n"))
        with self.assertRaisesRegex(mcp.CatalogError, "itself calls agents"):
            hosted.outputs(self.tmp)

    def test_a_router_offers_only_agents_with_a_when_line_and_nothing_calls_it(self) -> None:
        self.add_agent(ENTRY.replace("model:", "when: HR policies\nmodel:"))
        self.generate()
        cat = json.loads((self.tmp / hosted.COMPONENT / "contoso.json").read_text())
        self.assertEqual(cat["routes"]["hr-helper"], {"when": "HR policies", "groups": ["employee"]})
        self.assertNotIn("github-issuer", cat["routes"])
        pod = self.render()["Deployment", "contoso"]["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(pod["command"][-1], "/etc/agent/router.py")
        router = ENTRY.replace("tools: [contoso-hr:get_my_absences]", "tools: []\nrouter: true")
        for entry, want in ((router.replace("tools: []", "tools: [web-search]"), "a router has no tools"),
                            (router.replace("router: true", "router: true\nwhen: x"), "a router has no tools"),
                            (ENTRY.replace("model:", 'when: ""\nmodel:'), "when must be one line"),
                            (ENTRY.replace("model:", "agents: [contoso]\nmodel:"), "'contoso' is a router")):
            with self.subTest(want=want):
                self.setUp()
                self.add_agent(entry)
                with self.assertRaisesRegex(mcp.CatalogError, want):
                    hosted.outputs(self.tmp)


if __name__ == "__main__":
    unittest.main()
