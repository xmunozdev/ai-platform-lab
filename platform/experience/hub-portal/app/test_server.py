import base64
import io
import json
import re
import types
import unittest

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import changes
import explain
import flow_file
import server

CAT = {"servers": [{"target": "atlassian", "title": "Atlassian Rovo", "description": "Jira", "owner": "it",
                    "tier": "external", "dataClass": "internal", "auth": "Secret `atlassian-mcp`",
                    "tools": [{"name": "getJiraIssue", "access": "read", "roles": ["employee", "agent-jira-digest"],
                               "agents": ["contoso-assistant", "jira-digest"]},
                              {"name": "searchConfluence", "access": "read", "roles": ["employee"],
                               "agents": ["contoso-assistant"]}]}],
       "agents": {"jira-digest": {"owner": "ai-platform", "tier": "internal", "purpose": "Jira answers",
                                  "risk": "minimal", "oversight": "human-on-the-loop", "reviewed": "2026-12-10"}}}
POLICY = {"spec": {"traffic": {"rateLimit": {"conditional": [
    {"condition": 'jwt.realm_access.roles.exists(r, r.startsWith("agent-")) && request.path.startsWith("/mcp")',
     "policy": {"local": [{"key": "jwt.sub", "requests": 60, "unit": "Minutes"}]}},
    {"condition": 'jwt.realm_access.roles.exists(r, r.startsWith("agent-"))',
     "policy": {"local": [{"key": "jwt.sub", "tokens": 8334, "burst": 191666, "unit": "Hours"}]}},
    {"condition": 'has(jwt.preferred_username) && jwt.preferred_username == "luis"',
     "policy": {"local": [{"key": "jwt.sub", "tokens": 2000, "burst": 46000, "unit": "Hours"}]}},
    {"condition": "has(jwt.sub)",  # users: not shown as an agent budget
     "policy": {"local": [{"key": "jwt.sub", "tokens": 41667, "burst": 958333, "unit": "Hours"}]}}]}}}}
AGENT = {"metadata": {"name": "jira-digest"}, "spec": {"declarative": {"modelConfig": "jira-digest-model"}},
         "status": {"conditions": [{"type": "Ready", "status": "True"}]}}
MODELS = {"jira-digest-model": {"spec": {"model": "fast"}}}
HOSTED = {**CAT, "agents": {**CAT["agents"], "contoso-assistant": {
    "owner": "ai-platform", "tier": "internal", "purpose": "Employee assistant", "risk": "limited",
    "oversight": "human-in-the-loop", "reviewed": "2026-12-11",
    "hosted": {"model": "coder", "maxToolCalls": 8, "skills": ["cite-sources"]}}, "contoso-coder": {
    "owner": "ai-platform", "tier": "internal", "purpose": "Coding help", "risk": "limited",
    "oversight": "human-in-the-loop", "reviewed": "2026-12-14",
    "hosted": {"model": "coder", "maxToolCalls": 10, "groups": ["developer"], "linkedAccount": "github", "skills": []}}}}


class Budget(unittest.TestCase):
    def test_reads_requests_and_token_bucket(self):
        self.assertEqual(server.budget(POLICY), ["60 MCP requests per minute",
                                                 "200000 model tokens, refilled by 8334 per hour"])

    def test_missing_policy_is_no_budget(self):
        self.assertEqual(server.budget(None), [])


class Agents(unittest.TestCase):
    def test_agent_with_its_own_role_gets_identity_and_budget(self):
        [row] = server.agents(CAT, [AGENT], MODELS, ["b"])
        self.assertEqual((row["model"], row["ready"], row["tools"], row["identity"], row["budget"], row["owner"]),
                         ("fast", "True", ["getJiraIssue"], "own (role agent-jira-digest)", ["b"], "ai-platform"))

    def test_agent_without_agent_role_has_no_budget(self):
        other = {"metadata": {"name": "helper"}, "spec": {}}
        [row] = server.agents(CAT, [other], {}, ["b"])
        self.assertEqual((row["identity"], row["budget"], row["model"], row["ready"], row["owner"], row["risk"],
                          row["reviewed"]), ("the caller's", [], "-", "-", "-", "-", "-"))

    def test_hosted_agents_come_first_with_their_model_tools_and_surfaces(self):
        rows = server.agents(HOSTED, [AGENT], MODELS, ["b"])
        self.assertEqual([(r["name"], r["kind"]) for r in rows],
                         [("contoso-assistant", "hosted"), ("contoso-coder", "hosted"), ("jira-digest", "kagent")])
        a, c = rows[0], rows[1]
        self.assertEqual((a["model"], a["tools"], a["skills"], a["maxToolCalls"], a["groups"], a["ready"]),
                         ("coder", ["getJiraIssue", "searchConfluence"], ["cite-sources"], 8, [], "Unknown"))
        self.assertEqual(a["surfaces"], [("Contoso chat", "model contoso-assistant"),
                                         ("OpenCode", "lab/contoso-assistant")])
        self.assertEqual((c["groups"], c["linkedAccount"], c["tools"]), (["developer"], "github", []))
        self.assertNotIn("b", a["budget"])  # the user's budget, not the agents'

    def test_hosted_agent_state_comes_from_its_deployment(self):
        up = {"spec": {"replicas": 1}, "status": {"readyReplicas": 1, "conditions": [{"type": "Available", "status": "True"}]}}
        down = {"spec": {"replicas": 1}, "status": {"conditions": [{"type": "Available", "status": "False"}]}}
        rows = {r["name"]: r for r in server.agents(HOSTED, [], {}, [], {"contoso-assistant": up, "contoso-coder": down})}
        self.assertEqual((rows["contoso-assistant"]["ready"], rows["contoso-assistant"]["rollout"]), ("True", "1/1 ready"))
        self.assertEqual((rows["contoso-coder"]["ready"], rows["contoso-coder"]["rollout"]), ("False", "0/1 ready"))
        rows = {r["name"]: r for r in server.agents(HOSTED, [], {}, [], {})}
        self.assertEqual(rows["contoso-coder"]["ready"], "not deployed")
        rows = {r["name"]: r for r in server.agents(HOSTED, [], {}, [], None)}
        self.assertEqual(rows["contoso-coder"]["ready"], "Unknown")  # Deployments unreadable


PRICES = {"fast": {"input": 0.075, "output": 0.30}, "coder": {"input": 0.30, "output": 2.50}}
USER = "5f0c8a52-0000-4000-8000-000000000001"


def sample(caller, alias, kind, value):
    return {"metric": {"caller": caller, "alias": alias, "gen_ai_token_type": kind}, "value": [1765000000, str(value)]}


SERIES = {"1d": [sample("agent-jira-digest", "platform/fast", "input", 120000.4),
                 sample("agent-jira-digest", "platform/fast", "output", 30000),
                 sample(USER, "platform/coder", "input", 40000), sample(USER, "platform/coder", "output", 8000),
                 sample("agent-jira-digest", "platform/vision", "input", 500)],
          "7d": [sample("agent-jira-digest", "platform/fast", "input", 840000),
                 sample("agent-jira-digest", "platform/fast", "output", 210000)]}


class Costs(unittest.TestCase):
    def rows(self):
        return {(r["kind"], r["name"], r["alias"]): r["windows"] for r in server.costs(SERIES, PRICES)}

    def test_tokens_and_cost_per_caller_alias_and_window(self):
        rows = self.rows()
        jd, user = rows[("agent", "jira-digest", "fast")], rows[("user", USER, "coder")]
        self.assertEqual((jd["1d"]["input"], jd["1d"]["output"], jd["7d"]["output"]), (120000, 30000, 210000))
        self.assertAlmostEqual(jd["1d"]["cost"], 0.018, places=6)
        self.assertAlmostEqual(jd["7d"]["cost"], 0.126, places=6)
        self.assertAlmostEqual(user["1d"]["cost"], 0.032, places=6)
        self.assertEqual(user["7d"], {"input": 0, "output": 0, "cost": 0.0})

    def test_alias_without_price_has_no_cost_and_is_named_in_the_total(self):
        rows = server.costs(SERIES, PRICES)
        self.assertIsNone(self.rows()[("agent", "jira-digest", "vision")]["1d"]["cost"])
        t = server.totals(rows)
        self.assertAlmostEqual(t["1d"]["cost"], 0.05, places=6)
        self.assertEqual((t["1d"]["unpriced"], t["7d"]["unpriced"]), (["vision"], []))

    def test_callers(self):
        self.assertEqual([server.caller(c) for c in ("agent-jira-digest", USER, "unknown")],
                         [("agent", "jira-digest"), ("user", USER), ("no token", "listener chat (static key)")])

    def test_no_secret_is_no_grafana(self):
        self.addCleanup(setattr, server, "GRAFANA", server.GRAFANA)
        server.GRAFANA = server.pathlib.Path("/nonexistent")
        self.assertIsNone(server.grafana())


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                        serialization.NoEncryption()).decode()


def pull(n, ref, state="open", merged_at=None, body=""):
    return {"number": n, "title": f"t{n}", "state": state, "merged_at": merged_at, "body": body,
            "head": {"ref": ref, "sha": f"sha{n}", "repo": {"full_name": "xmunozdev/ai-platform-lab"}}}


class GitHub(unittest.TestCase):
    def test_app_jwt_is_rs256_signed_by_the_key_and_short_lived(self):
        jwt = server.app_jwt(12345, PEM, now=1000)
        head, body, sig = jwt.split(".")
        dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        KEY.public_key().verify(dec(sig), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        self.assertEqual(json.loads(dec(head))["alg"], "RS256")
        self.assertEqual(json.loads(dec(body)), {"iat": 940, "exp": 1540, "iss": "12345"})

    def test_installation_token_has_only_the_asked_permissions_and_is_reused_until_near_expiry(self):
        calls = []

        def fake(path, token, method="GET", body=None):
            calls.append((path, method, body, token.count(".")))
            return {"token": "ghs_x", "expires_at": "2099-01-01T00:00:00Z"}
        self.addCleanup(setattr, server, "gh_request", server.gh_request)
        server.gh_request = fake
        server._tokens.clear()
        conf = ("1", "42", PEM)
        self.assertEqual((server.installation_token(conf), server.installation_token(conf)), ("ghs_x", "ghs_x"))
        server.installation_token(conf, server.WRITE)
        self.assertEqual(calls[-1][2]["permissions"], {"contents": "write", "pull_requests": "write"})
        del calls[-1]
        self.assertEqual(calls, [("/app/installations/42/access_tokens", "POST",
                                  {"repositories": ["ai-platform-lab"],
                                   "permissions": {"pull_requests": "read", "checks": "read"}}, 2)])

    def test_main_files_reads_with_a_contents_read_token_and_reports_a_file_that_doesnt_parse(self):
        calls = []
        blob = {"content": base64.b64encode(b"{not json").decode()}

        def fake(path, token, method="GET", body=None):
            calls.append((path, body))
            if path.endswith("access_tokens"):
                return {"token": "ghs_x", "expires_at": "2099-01-01T00:00:00Z"}
            if "/git/ref/" in path:
                return {"object": {"sha": "c1"}}
            if "/git/trees/" in path:
                return {"sha": "t1", "tree": [{"path": "a.json", "sha": "b1", "mode": "100644", "type": "blob"}]}
            return blob
        self.addCleanup(setattr, server, "gh_request", server.gh_request)
        self.addCleanup(setattr, server, "github_conf", server.github_conf)
        server.gh_request, server.github_conf = fake, lambda: ("1", "42", PEM)
        server._tokens.clear()
        self.assertEqual(server.main_files(lambda f: json.loads(f["a.json"]), "a.json"),
                         (None, "a.json on main doesn't parse (JSONDecodeError)."))
        self.assertEqual(calls[0][1]["permissions"], {"contents": "read"})
        blob["content"] = base64.b64encode(b'{"ok": 1}').decode()
        self.assertEqual(server.main_files(lambda f: json.loads(f["a.json"]), "a.json"), ({"ok": 1}, ""))

    def test_lists_open_and_recently_merged_portal_prs_only(self):
        now = server.epoch("2026-12-08T00:00:00Z")
        pulls = [pull(1, "portal/a"), pull(2, "claude/b"), pull(3, "portal/c", "closed", "2026-12-01T00:00:00Z"),
                 pull(4, "portal/d", "closed", "2026-10-01T00:00:00Z"), pull(5, "portal/e", "closed"), pull(1, "portal/a")]
        fork = pull(6, "portal/f")
        fork["head"]["repo"] = {"full_name": "someone/fork"}
        self.assertEqual([p["number"] for p in server.portal_prs(pulls + [fork], now)], [1, 3])

    def test_row_has_portal_user_state_and_each_check(self):
        runs = [{"name": "check", "status": "completed", "conclusion": "success"},
                {"name": "e2e", "status": "in_progress", "conclusion": None}, {"name": "lint", "conclusion": "failure"}]
        row = server.pr_row(pull(3, "portal/c", "closed", "2026-12-01T00:00:00Z", "Change\nPortal-User: o@lab\n"), runs)
        self.assertEqual((row["user"], row["state"], row["checks"]),
                         ("o@lab", "merged", {"check": "success", "e2e": "in_progress", "guard": "-"}))

    def test_no_secret_is_no_github(self):
        self.addCleanup(setattr, server, "GITHUB", server.GITHUB)
        server.GITHUB = server.pathlib.Path("/nonexistent")
        self.assertIsNone(server.github_conf())


SCHEMA = ("mcp:\n" + "".join(f"  {f}: d\n" for f in (
    "target", "title", "description", "owner", "tier", "dataClass", "url", "auth", "auth.secret", "auth.secret.name",
    "auth.secret.key", "tenantBinding", "tools", "tools.name", "tools.access", "tools.flow"))
    + "roles:\n  groups: d\n  realmRoles: d\n  tools: d\n  workflows: d\n"
    + "".join(f"{s}:\n" + "".join(f"  {f}: d\n" for f in ("owner", "tier", "purpose", "tools", "risk", "oversight", "reviewed", *more)) for s, more in (
        ("agent", ("groups", "model", "maxToolCalls", "linkedAccount", "skills", "agents", "prompt")), ("inventory", ("manifest",)))))
ROLES_YAML = ("roles:\n  employee:\n    groups: [employee]\n    tools: [getJiraIssue]\n"
              "  hr-partner:\n    groups: [hr]\n    tools: []\n")
HELPER = ("owner: it\ntier: internal\npurpose: Help\nrisk: minimal\noversight: human-in-the-loop\nreviewed: 2026-12-10\n"
          "groups: [employee]\nmodel: fast\nmaxToolCalls: 3\ntools: [atlassian]\nprompt: |\n  You are helper.\n")
OPENCODE = '{\n  "provider": {"lab": {\n    "models": {\n      "fast": {},\n      "helper": {}\n    }\n  }}\n}\n'
MODELS_YAML = """# The file's header.
kind: AgentgatewayModel
metadata: {name: groq-a}
spec: {provider: Groq, match: {model: a-20b}, policies: {health: {eviction: {duration: 30s}}}}
---
# OpenRouter: 50 requests/day.
kind: AgentgatewayModel
metadata: {name: or-b}
spec: {provider: Openrouter, match: {model: b-free}}
---
# About every alias.
#
# fast's own note.
kind: AgentgatewayModel
metadata: {name: fast}
spec: {virtualModel: {failover: {targets: [{modelRef: {name: or-b}, priority: 2}, {modelRef: {name: groq-a}, priority: 1}]}}}
---
kind: AgentgatewayModel
metadata: {name: coder}
spec: {virtualModel: {failover: {targets: [{modelRef: {name: or-b}}]}}}
"""
M = "# BEGIN generated by platform/catalog/mcp.py\n# END generated by platform/catalog/mcp.py\n"
BUCKET_LINE = ("              - {key: jwt.sub, tokens: 8334, burst: 191666, unit: Hours}  # agents\n"
               "        # Users: the default daily budget, each.\n"
               "        - condition: has(jwt.sub) && !request.path.startsWith(\"/mcp\")\n"
               "          policy:\n            local:\n"
               "              - {key: jwt.sub, tokens: 41667, burst: 958333, unit: Hours}  # users\n")
REPO = {  # the files of main a change reads: a one-server catalog with its generated outputs
    "tenants/contoso/tools/rovo.yaml": "target: atlassian\ntitle: Rovo\ndescription: Jira\nowner: it\ntier: external\n"
                             "dataClass: internal\nurl: https://mcp.example.com/v2/mcp\n"
                             "auth:\n  secret: {name: rovo, key: authorization}\ntenantBinding: true\ntools:\n"
                             "  - {name: getJiraIssue, access: read, flow: [private]}\n",
    "tenants/contoso/roles.yaml": ROLES_YAML,
    "tenants/contoso/agents/inventory.yaml": "agents: {}\nskills: {}\n",
    "tenants/contoso/agents/helper.yaml": HELPER,
    "platform/catalog/schema.yaml": SCHEMA,
    "platform/catalog/README.md": M.replace("#", "<!--"),
    "platform/experience/hub-portal/manifests/catalog.json": "{}\n",
    "platform/identity/keycloak/manifests/realms/contoso.json": json.dumps({
        "roles": {"realm": []}, "groups": [{"name": "employee"}, {"name": "hr"}],
        "users": [{"username": "luis"}, {"username": "marta"},
                  {"username": "service-account-helper", "serviceAccountClientId": "helper"}]}),
    "platform/ai-gateway/agentgateway/manifests/agent-budget.yaml": "# a bucket\n" + BUCKET_LINE,
    **{f"platform/ai-gateway/mcp-gateway/manifests/{f}.yaml": M for f in ("mcp", "tool-allowlist", "tenant-binding", "token-exchange", "linked-accounts")},
}


class Changes(unittest.TestCase):
    def setUp(self):
        self.repo = dict(REPO)
        # The fixture's generated outputs are current, as on main.
        self.repo.update(changes.mcp.outputs(*self.load()))

    def load(self):
        import pathlib, tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for p, text in self.repo.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text)
        return changes.mcp.load_all(root), root

    def test_budget_is_a_daily_bucket_refilled_hourly_in_one_file(self):
        old, files = changes.budget_change(self.repo.get, " 300000 ")
        self.assertEqual((old, list(files)), (200000, [changes.BUDGET_FILE]))
        self.assertIn("{key: jwt.sub, tokens: 12500, burst: 287500, unit: Hours}", files[changes.BUDGET_FILE])
        self.assertEqual(changes.daily(changes.budget_change(self.repo.get, 1001)[1][changes.BUDGET_FILE]), 1001)
        self.assertIn("{key: jwt.sub, tokens: 41667, burst: 958333, unit: Hours}  # users", files[changes.BUDGET_FILE])

    def test_budget_not_above_zero_not_a_number_or_unchanged_is_refused(self):
        for bad in ("0", "-5", "1.5", "lots", "200000", str(changes.MAX_BUDGET + 1)):
            with self.assertRaises(changes.Refused, msg=bad):
                changes.budget_change(self.repo.get, bad)

    def test_user_override_is_added_changed_and_removed_above_the_default(self):
        old, files = changes.user_budget_change(self.repo.get, "luis", "48000")
        text = files[changes.BUDGET_FILE]
        self.assertEqual((old, list(files)), (1000000, [changes.BUDGET_FILE]))
        self.assertEqual(changes.user_budgets(text), (1000000, {"luis": 48000}))
        self.assertLess(text.index('jwt.preferred_username == "luis"'), text.index("# Users:"))
        self.assertIn("{key: jwt.sub, tokens: 2000, burst: 46000, unit: Hours}  # user luis", text)
        self.repo[changes.BUDGET_FILE] = text
        old, files = changes.user_budget_change(self.repo.get, "luis", 9000)
        self.assertEqual((old, changes.user_budgets(files[changes.BUDGET_FILE])), (48000, (1000000, {"luis": 9000})))
        old, files = changes.user_budget_remove(self.repo.get, "luis")
        self.assertEqual((old, files[changes.BUDGET_FILE]), (48000, REPO[changes.BUDGET_FILE]))

    def test_users_default_changes_only_its_line(self):
        old, files = changes.user_budget_change(self.repo.get, "", "2400000")
        self.assertEqual((old, changes.user_budgets(files[changes.BUDGET_FILE])), (1000000, (2400000, {})))
        self.assertEqual(changes.daily(files[changes.BUDGET_FILE]), 200000)

    def test_invalid_user_budgets_are_refused(self):
        for user, value, why in (("luis", "0", "above 0"), ("luis", "-5", "above 0"), ("luis", "lots", "whole number"),
                                 ("luis", str(changes.MAX_BUDGET + 1), "above 0"), ("nobody", "5", "unknown user"),
                                 ("service-account-helper", "5", "unknown user"), ('luis" || true', "5", "unknown user"),
                                 ("", "1000000", "already"), ("marta", "1000000", "default")):
            with self.assertRaisesRegex(changes.Refused, why, msg=user):
                changes.user_budget_change(self.repo.get, user, value)
        with self.assertRaisesRegex(changes.Refused, "no override"):
            changes.user_budget_remove(self.repo.get, "marta")

    def test_role_on_a_tool_changes_its_catalog_file_and_the_generated_outputs(self):
        files = changes.role_change(self.repo.get, set(self.repo), "getJiraIssue", "hr-partner")
        self.assertIn("hr-partner:\n    groups: [hr]\n    tools: [getJiraIssue]", files["tenants/contoso/roles.yaml"])
        self.assertEqual(set(files), {"tenants/contoso/roles.yaml", "platform/catalog/README.md", changes.mcp.PORTAL,
                                      "platform/ai-gateway/mcp-gateway/manifests/tool-allowlist.yaml"})
        self.assertIn('"employee", "hr"', files["platform/ai-gateway/mcp-gateway/manifests/tool-allowlist.yaml"])

    def test_unknown_role_present_role_unknown_tool_and_write_tool_are_refused(self):
        for tool, role, why in (("getJiraIssue", "admin", "unknown role admin"), ("getJiraIssue", "employee", "already grants"),
                                ("getJiraIssue", "Bad Role", "lower-case"), ("deleteIssue", "hr-partner", "not in the catalog"),
                                ("getJiraIssue, access: read", "hr-partner", "not in the catalog")):
            with self.assertRaisesRegex(changes.Refused, why):
                changes.role_change(self.repo.get, set(self.repo), tool, role)
        self.repo["tenants/contoso/tools/rovo.yaml"] = self.repo["tenants/contoso/tools/rovo.yaml"].replace("access: read", "access: write")
        with self.assertRaisesRegex(changes.Refused, "access write: only"):
            changes.role_change(self.repo.get, set(self.repo), "getJiraIssue", "hr-partner")


class BuildAgent(unittest.TestCase):
    """The agent form: a hosted agent from catalog parts, with the files the generators write."""
    def setUp(self):
        self.repo = dict(REPO)
        self.repo["tenants/contoso/agents/inventory.yaml"] = "agents: {}\nskills:\n  notes: {owner: it, tier: internal}\n"
        self.repo["platform/catalog/schema.yaml"] = SCHEMA + "skill:\n  name: d\n  description: d\n  tools: d\n"
        self.repo["platform/catalog/schema.yaml"] = self.repo["platform/catalog/schema.yaml"].replace("mcp:\n", "mcp:\n  auth.linkedAccount: d\n", 1)
        self.repo[changes.hosted.OPENCODE] = OPENCODE
        self.repo["tenants/contoso/agents/skills/notes/SKILL.md"] = "---\nname: notes\ndescription: Take notes\n---\nWrite notes.\n"
        self.repo["tenants/contoso/tools/dev.yaml"] = ("target: dev\ntitle: Dev\ndescription: Code\nowner: it\ntier: internal\n"
                                           "dataClass: public\nurl: https://dev.example.com/mcp\nauth: none\ntenantBinding: false\ntools:\n"
                                           "  - {name: read_code, access: read, flow: [private]}\n")
        self.repo["tenants/contoso/roles.yaml"] = ROLES_YAML + ("  developer:\n    groups: [developer]\n    tools: [read_code, get_me, get_user]\n")
        for target, tool in (("gh", "get_me"), ("gl", "get_user")):
            self.repo[f"tenants/contoso/tools/{target}.yaml"] = (
                f"target: {target}\ntitle: {target}\ndescription: Code host\nowner: it\ntier: external\n"
                f"dataClass: internal\nurl: https://{target}.example.com/mcp\n"
                f"auth:\n  linkedAccount: {'github' if target == 'gh' else 'gitlab'}\ntenantBinding: false\ntools:\n"
                f"  - {{name: {tool}, access: read, flow: [private]}}\n")
        for name, target, account in (("hubber", "gh", "github"), ("labber", "gl", "gitlab")):  # each code host needs an agent
            self.repo[f"tenants/contoso/agents/{name}.yaml"] = HELPER.replace("[atlassian]", f"[{target}]").replace(
                "[employee]", f"[developer]\nlinkedAccount: {account}")
        self.repo["platform/identity/keycloak/manifests/realms/contoso.json"] = json.dumps({
            "roles": {"realm": []}, "groups": [{"name": "employee"}, {"name": "hr"}, {"name": "developer"}],
            "identityProviders": [{"alias": "kubernetes"}, {"alias": "github"}, {"alias": "gitlab"}],
            "clients": [{"clientId": "lab-gateway-exchange"}],
            "users": [{"username": "luis"}]})
        self.repo[changes.hosted.MODELS] = ("# BEGIN generated by platform/catalog/hosted.py\n# END generated by platform/catalog/hosted.py\n")
        self.repo[changes.hosted.CHAT_MODELS] = "[]\n"
        self.repo["platform/agent-runtime/hosted-agents/manifests/kustomization.yaml"] = "\n"
        self.repo[changes.DOC] = ("<!-- generated:resources -->\n| Component | Containers | Limits total |\n|---|---|---|\n"
                                  "| platform/agent-runtime/hosted-agents | helper 32Mi/96Mi | 96 MiB |\n"
                                  "| platform/other | a 1Gi/1Gi, b 8Mi/8Mi (Job) | 1.00 GiB |\n"
                                  "| tenants/contoso/tools/t | t 64Mi/128Mi | 128 MiB |\n"
                                  "| **All** (excl. Jobs) | | **1.22 GiB** |\n<!-- /generated -->\n")
        root = self.tree()
        self.repo.update(changes.mcp.outputs(changes.mcp.load_all(root), root))
        self.repo.update(changes.hosted.outputs(self.tree()))

    def tree(self):
        import pathlib, tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for p, text in self.repo.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text)
        return root

    def build(self, **over):
        args = dict(name="hr-helper", purpose="Answers HR questions", model="fast", role="employee", skills=["notes"],
                    tools=["atlassian:getJiraIssue"], subagents=["helper"], cap="6", today="2026-12-17")
        args.update(over)
        return changes.agent_change(self.repo.get, set(self.repo), *args.values())

    def skill(self, **over):
        args = dict(name="meeting-notes", description="Summarise a meeting", instructions="Write short notes.\n1. Decisions.\n",
                    owner="it", tools=["dev:read_code"])
        args.update(over)
        return changes.skill_change(self.repo.get, set(self.repo), *args.values())

    def test_forms_parse_the_catalog_with_libyaml(self):
        self.assertIs(changes.mcp.LOADER, getattr(changes.mcp.yaml, "CSafeLoader", None))  # else a form takes a minute in the pod

    def test_new_skill_gets_its_file_inventory_line_and_generated_files_and_agents_can_then_list_it(self):
        files = self.skill()
        self.assertEqual(set(files), {"tenants/contoso/agents/skills/meeting-notes/SKILL.md", "tenants/contoso/agents/inventory.yaml", "platform/catalog/README.md"})
        self.assertEqual(files["tenants/contoso/agents/skills/meeting-notes/SKILL.md"],
                         "---\nname: meeting-notes\ndescription: Summarise a meeting\ntools: [dev:read_code]\n---\n"
                         "Write short notes.\n1. Decisions.\n")
        self.assertTrue(files["tenants/contoso/agents/inventory.yaml"].endswith("  notes: {owner: it, tier: internal}\n"
                                                                  "  meeting-notes: {owner: it, tier: internal}\n"))
        self.repo.update(files)
        root = self.tree()
        self.assertEqual(changes.mcp.stale(root), [])  # what check.sh would regenerate: nothing
        self.assertIn("hr-helper", self.build(skills=["meeting-notes"], tools=[], subagents=[], role="developer")["platform/catalog/README.md"])

    def test_skill_without_tools_has_no_tools_line(self):
        self.assertNotIn("tools:", self.skill(tools=[])["tenants/contoso/agents/skills/meeting-notes/SKILL.md"])

    def test_skill_form_refusals(self):
        for over, why in (({"name": "notes"}, "already exists"), ({"name": "Bad Name"}, "lowercase words"),
                          ({"owner": "nobody"}, "unknown owner 'nobody'"), ({"tools": ["dev:write_code"]}, "unknown tool"),
                          ({"tools": ["nope"]}, "unknown tool"), ({"description": "a\nb" * 100}, "description"),
                          ({"instructions": "ok\n---\nescaped: true\n"}, "front matter"),
                          ({"instructions": "  "}, "instructions"), ({"instructions": "x" * 5000}, "instructions")):
            with self.assertRaisesRegex(changes.Refused, why, msg=str(over)):
                self.skill(**over)

    def test_new_agent_gets_its_catalog_files_and_every_generated_output(self):
        files = self.build(role="hr-partner")
        self.assertEqual(set(files), {
            "tenants/contoso/agents/hr-helper.yaml", "clients/opencode/agents/hr-helper.md", changes.hosted.OPENCODE, "platform/catalog/README.md",
            changes.mcp.PORTAL, changes.hosted.AGENT_CLIENTS, changes.hosted.MODELS, changes.hosted.CHAT_MODELS,
            "platform/ai-gateway/mcp-gateway/manifests/tool-allowlist.yaml", "platform/agent-runtime/hosted-agents/manifests/hr-helper/kustomization.yaml",
            "platform/agent-runtime/hosted-agents/manifests/hr-helper.json", "platform/agent-runtime/hosted-agents/manifests/kustomization.yaml",
            changes.DOC})
        self.assertIn("| platform/agent-runtime/hosted-agents | helper 32Mi/96Mi, hr-helper 32Mi/96Mi | 192 MiB |", files[changes.DOC])
        self.assertIn("| **All** (excl. Jobs) | | **1.31 GiB** |", files[changes.DOC])
        agent = changes.mcp.read_yaml(files["tenants/contoso/agents/hr-helper.yaml"])
        self.assertEqual({k: agent[k] for k in ("groups", "model", "maxToolCalls", "agents", "skills")},
                         {"groups": ["hr"], "model": "fast", "maxToolCalls": 6, "agents": ["helper"], "skills": ["notes"]})
        self.assertIn("You have 6 tool calls", agent["prompt"])
        self.assertIn('"clientId": "hr-helper"', files[changes.hosted.AGENT_CLIENTS])
        self.assertIn("system:serviceaccount:agents:hr-helper", files[changes.hosted.AGENT_CLIENTS])

    def test_the_files_are_what_the_generators_give_so_check_passes(self):
        self.repo.update(self.build())
        root = self.tree()
        self.assertEqual(changes.mcp.stale(root), [])
        self.assertEqual(changes.hosted.stale(root), [])

    def test_unknown_parts_a_taken_name_and_bad_input_are_refused(self):
        for over, why in (({"skills": ["nope"]}, "unknown skill"), ({"tools": ["nope"]}, "unknown tool"),
                          ({"tools": ["atlassian:nope"]}, "unknown tool"), ({"subagents": ["nope"]}, "unknown agent"),
                          ({"model": "gpt"}, "unknown model"), ({"role": "admin"}, "unknown role"),
                          ({"name": "helper"}, "already exists"), ({"name": "Bad Name"}, "name"),
                          ({"cap": "0"}, "1-20"), ({"cap": "many"}, "whole number"), ({"purpose": " "}, "purpose"),
                          ({"skills": [], "tools": [], "subagents": []}, "at least one")):
            with self.assertRaisesRegex(changes.Refused, why, msg=str(over)):
                self.build(**over)

    def test_a_linked_account_tool_gives_the_agent_that_linked_account_and_two_are_refused(self):
        files = self.build(tools=["gh:get_me", "atlassian"], role="developer")
        self.assertIn("model: fast\nmaxToolCalls: 6\nlinkedAccount: github\n", files["tenants/contoso/agents/hr-helper.yaml"])
        self.assertIn('LINKED_ACCOUNT, value: "github"', files["platform/agent-runtime/hosted-agents/manifests/hr-helper/kustomization.yaml"])
        with self.assertRaisesRegex(changes.Refused, "github and gitlab linked accounts"):
            self.build(tools=["gh:get_me", "gl:get_user"], role="developer")

    def test_a_tool_the_role_can_never_call_is_refused_and_with_the_role_it_is_built(self):
        with self.assertRaisesRegex(changes.Refused, "read_code needs developer, which hr-helper can never carry"):
            self.build(tools=["dev:read_code"])
        self.assertIn("groups: [developer]", self.build(tools=["dev:read_code"], role="developer")["tenants/contoso/agents/hr-helper.yaml"])


    def test_a_role_adds_its_block_and_regenerates_and_unknown_parts_are_refused(self):
        realm = json.loads(self.repo[changes.hosted.REALM])
        self.repo[changes.hosted.REALM] = json.dumps({**realm, "groups": [*realm["groups"], {"name": "finance"}]})
        before = self.repo[changes.mcp.ROLES]
        files = changes.role_new_change(self.repo.get, set(self.repo), "finance-analyst", ["finance"], ["read_code"], ["helper"], [])
        self.assertIn("  finance-analyst:\n    groups: [finance]\n    tools: [read_code]\n", files[changes.mcp.ROLES])
        self.assertIn("groups: [employee, finance]\n", files["tenants/contoso/agents/helper.yaml"])
        self.assertIn('"groups=employee,finance"', files["platform/agent-runtime/hosted-agents/manifests/helper/kustomization.yaml"])
        self.assertIn(changes.mcp.PORTAL, files)
        for args, why in ((("finance-analyst", ["hr"], ["read_code"], [], []), "already exists"),
                          (("new", ["nobody"], ["read_code"], [], []), "unknown group 'nobody'"),
                          (("new", ["hr"], ["drop_table"], [], []), "unknown tool 'drop_table'"),
                          (("new", ["hr"], [], ["helper"], []), "at least one tool"),
                          (("new", ["hr"], ["read_code"], ["ghost"], []), "unknown agent 'ghost'"),
                          (("new", ["hr"], [], [], ["ghost"]), "unknown workflow 'ghost'"),
                          (("new", [], ["read_code"], [], []), "at least one group"),
                          (("new", ["hr"], [], [], []), "at least one tool"),
                          (("Bad Name", ["hr"], ["read_code"], [], []), "lower-case")):
            self.repo[changes.mcp.ROLES] = files[changes.mcp.ROLES] if "already" in why else before
            with self.assertRaisesRegex(changes.Refused, why):
                changes.role_new_change(self.repo.get, set(self.repo), *args)


class BuildWorkflow(BuildAgent):
    """The workflow form: a workflow file from catalog parts and the regenerated outputs."""
    ROWS = [{"id": "", "kind": "tool", "target": "read_code", "text": "path=README.md\nref = main"},
            {"id": "ask", "kind": "agent", "target": "helper", "text": "Summarise {{read_code}}"}]

    def setUp(self):
        super().setUp()
        realm = json.loads(self.repo[changes.hosted.REALM])
        realm["scopeMappings"] = [{"client": "lab-gateway-exchange", "roles": ["employee"]}]  # the real realm's exchange client has one
        self.repo[changes.hosted.REALM] = json.dumps(realm)
        self.repo.update(changes.hosted.outputs(self.tree()))

    def flow(self, **over):
        args = dict(name="code-digest", description="Read the code and summarise it", trigger="chat", role="developer", rows=self.ROWS,
                    max_steps="")
        args.update(over)
        return changes.workflow_change(self.repo.get, set(self.repo), *args.values())

    def test_a_chat_workflow_is_its_file_and_the_generated_runner_files(self):
        files = self.flow()
        self.assertEqual(files["tenants/contoso/workflows/code-digest.yaml"], (
            "# Workflow code-digest (ADR 0042). Edit this file, then run `python3 platform/catalog/hosted.py`.\n"
            "description: Read the code and summarise it\ntrigger: chat\nmaxSteps: 2\nsteps:\n"
            "  - id: read_code\n    tool: read_code\n    args: {path: \"README.md\", ref: \"main\"}\n"
            "  - id: ask\n    agent: helper\n    ask: \"Summarise {{read_code}}\"\n"))
        self.assertIn("workflow-code-digest", files["platform/agent-runtime/hosted-agents/manifests/workflows/catalog.json"])
        self.assertIn("workflow-code-digest", files["platform/agent-runtime/hosted-agents/manifests/workflows/workflows.yaml"])
        self.assertEqual(files[changes.hosted.REALM].count("workflow-code-digest"), 0)  # a chat workflow has no identity of its own
        self.assertNotIn("tenants/contoso/tools/dev.yaml", files)  # and no tool grant

    def test_a_condition_is_written_with_its_branches(self):
        check = {"kind": "if", "step": "read_code", "contains": "TODO", "then": [self.ROWS[1]],
                 "else": [{"id": "again", "kind": "tool", "target": "read_code", "text": ""}]}
        text = self.flow(rows=[self.ROWS[0], check])["tenants/contoso/workflows/code-digest.yaml"]
        self.assertTrue(text.endswith(
            "  - id: check\n    if: {step: read_code, contains: \"TODO\"}\n"
            "    then:\n      - id: ask\n        agent: helper\n        ask: \"Summarise {{read_code}}\"\n"
            "    else:\n      - id: again\n        tool: read_code\n"), text)
        self.assertIn("maxSteps: 4\n", text)  # branches included

    def test_a_misplaced_step_is_refused_with_its_reason(self):
        read, ask = self.ROWS
        approval = {"kind": "approval", "target": "developer", "text": "ok?"}
        check = lambda **over: {"kind": "if", "step": "read_code", "contains": "x", "then": [ask], "else": [], **over}
        for rows, why in (([read, check(then=[approval])], "not inside an if"), ([approval, {**approval, "id": "again"}], "one approval"),
                          ([{**read, "text": "path={{ask}}"}, ask], "{{ask}} is not an earlier step"),
                          ([read, check(then=[check(id="inner")])], "an if inside an if"), ([read, check(then=[])], "needs a then branch"),
                          ([read, check(step="")], "if needs"), ([read, check(step="x}, then: [")], "pick the step"),
                          ([check(), read], "if needs"), ([read, check(contains="")], "if needs"),
                          ([{**read, "id": f"r{i}"} for i in range(21)], "1-20 steps"), ("tool", "1-20 steps"), (5, "1-20 steps"), ([7], "kind")):
            with self.assertRaises(changes.Refused, msg=rows) as e:
                self.flow(rows=rows)
            self.assertIn(why, str(e.exception))

    def errors(self, rows, trigger="chat"):
        tools = {"read_code": {"name": "read_code", "roles": ["developer"]}, "book": {"name": "book", "roles": ["hr"], "afterApproval": True}}
        return changes.step_errors(trigger, rows, tools, {"helper"}, {"hr", "developer"})[0]

    def test_every_wrong_step_gets_its_own_error_and_a_right_one_none(self):
        read, ask = {**self.ROWS[0], "id": "read"}, {**self.ROWS[1], "text": "{{read}}"}
        self.assertEqual(self.errors([read, ask]), ["", ""])
        check = {"id": "check", "kind": "if", "step": "read", "contains": "", "then": [{**ask, "text": "{{late}}"}], "else": [{**ask, "id": "b", "text": "ok"}]}
        late = {"id": "late", "kind": "tool", "target": "read_code", "text": "no equals"}
        got = self.errors([read, check, late, {"id": "approval", "kind": "approval", "target": "hr", "text": "ok?"},
                           {"id": "book", "kind": "tool", "target": "book", "text": "who={{approver}}"}, {**read, "id": "z"}])
        for text, want in zip(got, ("", "if needs {step", "{{late}} is not an earlier step", "", "`name=value`", "", "", "as the approver (role hr)"), strict=True):
            self.assertEqual(want in text and bool(text) == bool(want), True, (text, want))
            self.assertNotIn("tenants/", text)
        self.assertIn("only tools run", self.errors([ask], "schedule")[0])
        self.assertEqual(self.errors([]), [])

    def test_the_canvas_and_the_catalog_refuse_a_step_in_the_same_words(self):
        for rows in ([{"id": "x", "kind": "tool", "target": "get_moon", "text": ""}], [{"id": "x", "kind": "agent", "target": "helper", "text": ""}]):
            with self.assertRaises(changes.Refused) as e:
                self.flow(rows=rows)
            self.assertTrue(str(e.exception).endswith(f"step x: {self.errors(rows)[0]}"), str(e.exception))

    def test_an_agent_can_be_built_beside_a_workflow_a_role_grants(self):
        self.repo.update(self.flow())
        self.assertIn("code-digest", self.repo["tenants/contoso/roles.yaml"])
        files = self.build()
        self.assertIn("tenants/contoso/agents/hr-helper.yaml", files)
        self.assertFalse([f for f in files if "/workflows/" in f])  # the workflow's files stay as they are

    def test_a_timer_workflow_grants_nothing_and_changes_no_realm(self):
        nightly = dict(name="nightly", trigger="0 2 * * *", role="", rows=[{"kind": "tool", "target": "read_code", "text": ""}])
        with self.assertRaises(changes.Refused) as e:
            self.flow(**nightly)  # the runner may not call read_code
        self.assertIn("must name workflow-runner", str(e.exception))
        self.repo.update(self.flow())  # a first workflow brings the runner's client and role into the realm
        self.repo["tenants/contoso/roles.yaml"] += "  runner:\n    realmRoles: [workflow-runner]\n    tools: [read_code]\n"
        timer = self.flow(**nightly)
        self.assertIn("trigger: {schedule: \"0 2 * * *\"}", timer["tenants/contoso/workflows/nightly.yaml"])
        self.assertNotIn("role:", timer["tenants/contoso/workflows/nightly.yaml"])
        self.assertNotIn(changes.hosted.REALM, timer)
        self.assertFalse([p for p in timer if p.startswith("tenants/contoso/tools/")])

    def test_the_form_refuses_what_the_catalog_would(self):
        for over, why in (({"name": "Bad Name"}, "lowercase words"), ({"trigger": "daily"}, "five cron fields"),
                          ({"role": "agent-x"}, "needs a role"), ({"role": ""}, "needs a role"), ({"rows": []}, "steps"),
                          ({"rows": [{"kind": "tool", "target": "get_moon", "text": ""}]}, "unknown tool"),
                          ({"rows": [{"kind": "tool", "target": "read_code", "text": "no equals"}]}, "name=value"),
                          ({"rows": [{"kind": "agent", "target": "helper", "text": ""}]}, "ask must be text"),
                          ({"rows": [{"kind": "shell", "target": "rm", "text": "x"}]}, "kind"),
                          ({"rows": [{"id": "a: b", "kind": "tool", "target": "read_code", "text": ""}]}, "an id is lowercase"),
                          ({"rows": [{"kind": "tool", "target": "read_code", "text": "a b=c"}]}, "name=value"),
                          ({"rows": [{"kind": "approval", "target": "agent-x", "text": "ok"}]}, "approval needs"),
                          ({"max_steps": "40"}, "maxSteps must be 1-20"),
                          ({"trigger": "0 2 * * *", "rows": [{"kind": "agent", "target": "helper", "text": "hi"}]}, "only tools run")):
            with self.assertRaises(changes.Refused, msg=over) as e:
                self.flow(**over)
            self.assertIn(why, str(e.exception))
        self.repo.update(self.flow())
        with self.assertRaises(changes.Refused):
            self.flow()  # it exists now


COMMENTED = """# Why this workflow exists.
description: Read the code  # one line
trigger: chat
maxSteps: 4  # a run stops here
steps:
  # Reads first.
  - id: read
    tool: read_code  # the only reader
    args:
      path: "README.md"  # the entry page
      # A branch, not a tag.
      ref: main

  # Then decides.
  - id: check
    if: {step: read, contains: 'TODO'}  # case doesn't matter
    then:
      # The long way.
      - id: ask
        agent: helper
        ask: >
          Summarise
          {{read}}
    # Nothing to do.
    else:
      - {id: again, tool: read_code, args: {path: "x"}}  # one line
  - id: last
    tool: read_code
# The end.
"""


class EditWorkflow(unittest.TestCase):
    """The canvas over an existing file: what it opens, and what a save changes in the text."""
    def setUp(self):
        base = BuildWorkflow()  # its repo, not its tests
        self.addCleanup(base.doCleanups)
        base.setUp()
        self.repo = base.repo
        self.repo.update(base.flow())
        self.path = "tenants/contoso/workflows/code-digest.yaml"
        self.repo[self.path] = COMMENTED
        self.repo.update(changes.hosted.outputs(base.tree()))
        self.rows = [flow_file.row(st) for st in changes.mcp.read_yaml(COMMENTED)["steps"]]

    def save(self, rows=None, opened=None, limit="4"):
        rows = json.loads(json.dumps(self.rows if rows is None else rows))
        return changes.workflow_edit(self.repo.get, set(self.repo), "code-digest", opened or changes.version(self.repo[self.path]), rows, limit)

    def refused(self, why, **over):
        with self.assertRaises(changes.Refused) as e:
            self.save(**over)
        self.assertIn(why, str(e.exception))

    def test_one_changed_value_changes_only_itself(self):
        for place, value, before, after in (
                ((0, "text"), "path=docs/a.md\nref=main", 'path: "README.md"  #', 'path: "docs/a.md"  #'),
                ((1, "contains"), "FIXME é", "contains: 'TODO'}  #", 'contains: "FIXME é"}  #'),
                ((1, "then", 0, "text"), "Two\nlines", "ask: >\n          Summarise\n          {{read}}\n", 'ask: "Two\\nlines"\n'),
                ((1, "else", 0, "text"), "path=y", 'args: {path: "x"}}  #', 'args: {path: "y"}}  #'),
                ((2, "id"), "final", "- id: last", "- id: final"),
                ((2, "text"), "ref=dev", "- id: final\n    tool: read_code\n", '- id: final\n    tool: read_code\n    args: {ref: "dev"}\n')):
            old, target = self.repo[self.path], self.rows
            for key in place[:-1]:
                target = target[key]
            target[place[-1]] = value
            files = self.save()
            self.assertEqual(files[self.path], old.replace(before, after))
            self.assertNotEqual(files[self.path], old)
            self.assertEqual(sorted(files), ["platform/agent-runtime/hosted-agents/manifests/workflows/catalog.json", self.path])
            self.repo.update(files)
            self.rows = [flow_file.row(st) for st in changes.mcp.read_yaml(files[self.path])["steps"]]
        self.assertEqual(len(flow_file.comments(old)), len(flow_file.comments(COMMENTED)))

    def test_moved_added_and_deleted_steps_leave_the_others_and_their_comments(self):
        read, check, last = self.rows
        ask = check["then"][0]
        new = {"id": "more", "kind": "tool", "target": "read_code", "text": ""}
        text = self.save([read, {**check, "then": [new]}, ask, last], limit="5")[self.path]
        self.assertIn("maxSteps: 5  # a run stops here\n", text)
        self.assertIn("    then:\n      - id: more\n        tool: read_code\n    # Nothing to do.\n    else:\n", text)
        self.assertIn("  # The long way.\n  - id: ask\n    agent: helper\n    ask: >\n      Summarise\n      {{read}}\n  - id: last\n", text)
        self.assertEqual(text.split("  # Then decides.")[0].replace("5  #", "4  #"), COMMENTED.split("  # Then decides.")[0])
        text = self.save([read, last])[self.path]  # its own comments go with a deleted step
        self.assertEqual(text, COMMENTED[:COMMENTED.index("\n  # Then decides.")] + COMMENTED[COMMENTED.index("  - id: last"):])
        text = self.save([read, {**check, "else": []}, last])[self.path]
        self.assertIn("    # Nothing to do.\n  - id: last\n", text)
        self.repo[self.path] = text
        back = self.save([read, {**check, "else": [new]}, last])[self.path]
        self.assertIn("          {{read}}\n    else:\n      - id: more\n", back)

    def test_a_save_that_changes_nothing_or_isnt_from_mains_version_is_refused(self):
        self.refused("nothing changed")
        opened = changes.version(COMMENTED)
        self.rows[0]["text"] = "path=other.md\nref=main"
        self.assertIn(self.path, self.save(opened=opened))
        self.repo[self.path] = COMMENTED.replace("one line", "a line")
        self.refused("changed on main since you opened it", opened=opened)
        del self.repo[self.path]
        with self.assertRaises(changes.Refused):
            changes.workflow_edit(self.repo.get, set(self.repo), "code-digest", opened, self.rows, "4")

    def test_an_edit_is_refused_when_the_catalog_would_or_a_comment_would_be_lost(self):
        read, check, last = self.rows
        self.refused("up to 5: raise the limit", rows=[read, check, last, {**last, "id": "z", "was": ""}])
        self.refused("{{gone}} is not an earlier step", rows=[read, {**check, "then": [{**check["then"][0], "text": "{{gone}}"}]}, last])
        self.refused("edit it in Git", rows=[{**read, "text": "path=README.md"}, check, last])  # args' own comments
        self.refused("steps", rows=[])
        self.refused("maxSteps must be 1-20", limit="0")

    def test_values_that_dont_fit_a_line_open_and_save_as_they_are(self):
        args = {"jql": 'project = "A" AND x >= -1d', "note": "two\nlines", "pad": " x ", "q": '"quoted"', "none": ""}
        text = flow_file.arg_text(args)
        self.assertEqual(text.count("\n"), 4)
        st = changes.form_steps([{"kind": "tool", "target": "read_code", "text": text}], [0])[0]
        self.assertEqual(st["args"], args)


class ChangeSteps(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def fake(path, token, method="GET", body=None):
            self.calls.append((method, path))
            if "/git/blobs/" in path:
                return {"content": base64.b64encode(path.rsplit("/", 1)[1].encode()).decode()}
            return {"sha": "s1", "number": 9}
        self.addCleanup(setattr, server, "gh_request", server.gh_request)
        server.gh_request = fake
        self.addCleanup(setattr, server, "installation_token", server.installation_token)
        server.installation_token = lambda conf, permissions: "ghs_w"
        self.addCleanup(setattr, server, "Snapshot", server.Snapshot)

        class Snap(server.Snapshot):
            def __init__(snap, token):
                snap.token, snap.commit, snap.tree, snap.cache = token, "main1", "tree1", {}
                snap.blobs = {"tenants/contoso/a.yaml": ("b1", "100644"), "tenants/contoso/b.yaml": ("b2", "100644"), "other/c.yaml": ("b3", "100644")}
        server.Snapshot = Snap

    def run_form(self, make, warm):
        request = types.SimpleNamespace(url=types.SimpleNamespace(path="/agents"))
        return "".join(server.change_steps(request, None, lambda what: "feat(a): t", make, "a", warm, "o@lab"))

    def test_steps_come_in_order_then_the_pr_and_the_files_are_read_once_each(self):
        page = self.run_form(lambda snap: ("What.", {"tenants/contoso/a.yaml": snap.read("tenants/contoso/a.yaml") + "!"}), ("tenants/contoso/*.yaml",))
        steps = re.findall(r"<li[^>]*>(.*?)</li>", page.split('class="steps"', 1)[1])
        self.assertEqual(steps[:3], ["Reading main from GitHub", "Reading 2 catalog files from main",
                                     "Checking the request and generating the files"])
        self.assertEqual(steps[-2:], ["Opening the pull request", "Done"])
        # Each step is marked running as it starts (the CSS spins only the last one); the end is marked done.
        self.assertIn('<li class="running">Reading main from GitHub</li>', page)
        self.assertIn('<li class="done">Done</li>', page)
        self.assertIn('id="opened"', page)
        self.assertEqual(sorted(p for m, p in self.calls if "/git/blobs/" in p), [f"/repos/{server.REPO}/git/blobs/b1", f"/repos/{server.REPO}/git/blobs/b2"])

    def test_a_refusal_ends_the_steps_and_opens_no_pr(self):
        def make(snap):
            raise changes.Refused("unknown role x")
        page = self.run_form(make, ())
        self.assertIn('<li class="failed">Stopped</li>', page)
        self.assertIn("Refused: unknown role x. No PR was opened.", page)
        self.assertEqual([m for m, p in self.calls if m == "POST"], [])


class OpenPR(unittest.TestCase):
    def test_one_commit_on_main_with_only_the_changed_files_and_the_user_in_the_pr(self):
        calls = []

        def fake(path, token, method="GET", body=None):
            calls.append((method, path, body))
            return {"sha": "s1", "number": 9}
        self.addCleanup(setattr, server, "gh_request", server.gh_request)
        server.gh_request = fake
        snap = server.Snapshot.__new__(server.Snapshot)
        snap.token, snap.commit, snap.tree, snap.blobs = "ghs_w", "main1", "tree1", {"a.yaml": ("b1", "100644")}
        self.assertEqual(server.open_pr(snap, {"a.yaml": "x"}, "feat(a): t", "What.", "o@lab", "a"), 9)
        tree, commit, ref, pr = calls
        self.assertEqual((tree[2]["base_tree"], [e["path"] for e in tree[2]["tree"]]), ("tree1", ["a.yaml"]))
        self.assertEqual(commit[2]["parents"], ["main1"])
        self.assertRegex(ref[2]["ref"], r"^refs/heads/portal/a-\d{8}-\d{6}-[0-9a-f]{4}$")
        self.assertEqual((pr[1], pr[2]["base"], pr[2]["head"]), ("/repos/xmunozdev/ai-platform-lab/pulls", "main",
                                                                 ref[2]["ref"].removeprefix("refs/heads/")))
        self.assertIn("Portal-User: o@lab", pr[2]["body"])

    def test_form_posts_from_another_origin_are_refused(self):
        req = lambda **h: type("R", (), {"headers": h})()
        self.assertTrue(server.same_origin(req(origin="https://hub.lab", host="hub.lab")))
        for h in ({"host": "hub.lab"}, {"origin": "https://evil.example", "host": "hub.lab"},
                  {"origin": "http://hub.lab", "host": "hub.lab"}):
            self.assertFalse(server.same_origin(req(**h)))


class Explain(unittest.TestCase):
    CRDS = """apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
spec:
  names: {kind: Agent}
  versions:
    - name: v1alpha1
      storage: false
      schema: {openAPIV3Schema: {properties: {spec: {description: Old.}}}}
    - name: v1alpha2
      storage: true
      schema:
        openAPIV3Schema:
          properties:
            kind: {description: "Kind is a string value. More text."}
            spec:
              description: |-
                AgentSpec is the spec.

                Second paragraph.
              properties:
                tools:
                  type: array
                  items: {properties: {toolNames: {description: The names of the tools., type: array}}}
"""

    def test_field_docs_take_the_storage_version_and_the_first_sentence(self):
        docs = explain.field_docs(self.CRDS, ["Agent"])
        self.assertEqual(docs, {"Agent": {"kind": "Kind is a string value.", "spec": "AgentSpec is the spec.",
                                          "spec.tools.toolNames": "The names of the tools."}})
        self.assertEqual(explain.field_docs(self.CRDS, ["ModelConfig"]), {})

    def test_each_line_gets_the_crd_then_the_schema_then_its_comment(self):
        docs = explain.field_docs(self.CRDS, ["Agent"])
        text = ("# header\nkind: Agent\nspec:\n  tools:\n    - toolNames:\n        - a  # first tool\n"
                "  prompt: |\n    hello: world\n---\nkind: Other\nspec: x  # mine\n")
        got = explain.explain(text, docs, {"spec.tools": "Schema says."})
        self.assertEqual([w for _, w in got], [
            "", "Kind is a string value.", "AgentSpec is the spec.", "Schema says.", "The names of the tools.",
            "An item of toolNames", explain.NONE, "", "Next document", explain.NONE, "mine"])

    def test_inline_maps_explain_each_key_and_front_matter_stops_at_its_end(self):
        got = explain.explain("tools:\n  - {name: x, roles: [a]}\n", {}, {"tools.name": "N.", "tools.roles": "R."})
        self.assertEqual(got[1][1], "name: N.; roles: R.")
        md = explain.explain("---\nmodel: m\n---\nPrompt # not yaml\n", {}, {"model": "M."}, front_matter=True)
        self.assertEqual([w for _, w in md][1:], ["M.", "End of the front matter", ""])

    def test_only_files_the_catalog_names_are_shown(self):
        class Snap:
            blobs = {"tenants/contoso/tools/hr.yaml": 0, "platform/tools/web/mcp-server.yaml": 0, "tenants/contoso/agents/inventory.yaml": 0, "tenants/contoso/agents/helper.yaml": 0,
                     "platform/x/agent.yaml": 0, "tenants/contoso/secret.yaml": 0}
            texts = {"tenants/contoso/tools/hr.yaml": "target: contoso-hr\n", "platform/tools/web/mcp-server.yaml": "target: web\n",
                     "tenants/contoso/agents/inventory.yaml": "agents:\n  digest: {manifest: platform/x/agent.yaml}\n"
                                               "  gone: {manifest: platform/y.yaml}\n"}

            def read(self, path):
                return self.texts[path]
        snap = Snap()
        self.assertEqual(server.catalog_file(snap, "mcp", "contoso-hr"), ("tenants/contoso/tools/hr.yaml", "mcp", False))
        self.assertEqual(server.catalog_file(snap, "mcp", "web"), ("platform/tools/web/mcp-server.yaml", "mcp", False))
        self.assertEqual(server.catalog_file(snap, "agents", "helper"), ("tenants/contoso/agents/helper.yaml", "agent", False))
        self.assertEqual(server.catalog_file(snap, "agents", "digest"), ("platform/x/agent.yaml", None, False))
        for kind, name in (("mcp", "secret"), ("mcp", "hr"), ("agents", "gone"), ("agents", "nobody"),
                           ("mcp", "../secret"), ("agents", "Helper"), ("agents", "inventory")):
            self.assertIsNone(server.catalog_file(snap, kind, name), (kind, name))


KS = {"metadata": {"name": "hub-portal"}, "status": {"lastAppliedRevision": "main@sha1:abc", "conditions": [
    {"type": "Ready", "status": "True", "message": "Applied revision: main@sha1:abc"}]}}
HR = {"metadata": {"name": "kagent"}, "status": {"history": [{"chartName": "kagent", "chartVersion": "0.7.2", "status": "failed"},
                                                             {"chartName": "kagent", "chartVersion": "0.7.1", "status": "deployed"}],
                                                 "conditions": [{"type": "Ready", "status": "False",
                                                                 "message": "upgrade <failed>"}]}}


class Status(unittest.TestCase):
    def test_flux_rows_have_ready_message_and_applied_revision_not_ready_first(self):
        rows = server.flux_rows({"Kustomization": [KS, {"metadata": {"name": "new"}}], "HelmRelease": [HR]})
        self.assertEqual(rows, [
            {"kind": "HelmRelease", "name": "kagent", "ready": "False", "message": "upgrade <failed>",
             "revision": "kagent@0.7.1"},
            {"kind": "Kustomization", "name": "new", "ready": "Unknown", "message": "", "revision": "-"},
            {"kind": "Kustomization", "name": "hub-portal", "ready": "True",
             "message": "Applied revision: main@sha1:abc", "revision": "main@sha1:abc"}])

    def test_ci_results_take_mains_vm_smoke_and_the_last_edge_check_that_ran(self):
        combined = {"sha": "abcdef0123", "statuses": [{"context": "ci", "state": "failure"},
                                                       {"context": "vm-smoke", "state": "success", "description": "ok"}]}
        runs = [{"conclusion": "skipped", "html_url": "u1", "head_sha": "1111111aa"},
                {"conclusion": "failure", "status": "completed", "html_url": "u2", "head_sha": "2222222bb"}]
        smoke, edge = server.ci_results(combined, runs)
        self.assertEqual(smoke, {"name": "vm-smoke", "result": "success", "commit": "abcdef0", "detail": "ok",
                                 "url": f"https://github.com/{server.REPO}/commit/abcdef0123"})
        self.assertEqual(edge, {"name": "Edge check", "result": "failure", "commit": "2222222", "detail": "",
                                "url": "u2"})
        smoke, edge = server.ci_results({"sha": "abc", "statuses": []}, [{"conclusion": None, "status": "in_progress",
                                                                          "html_url": "u", "head_sha": "x"}])
        self.assertEqual((smoke["result"], edge["result"]), ("not reported", "in_progress"))
        self.assertEqual(server.ci_results({"sha": "abc"}, [])[1]["result"], "no run")


STREAMS = [
    {"stream": {"service_name": "lab-gateway", "agent": "contoso-assistant", "sub": "u-marta", "tool": "getJiraIssue",
                "decision": "allow", "http_response_status_code": "200"},
     "values": [["1765800000000000000", "line"], ["1765700000000000000", "line"]]},
    {"stream": {"service_name": "lab-gateway"},
     "values": [["1765900000000000000", "line", {"structuredMetadata": {
         "agent": "jira-digest-agent", "sub": "u-sa", "agw_ai_original_model": "fast", "decision": "deny"}}]]}]


class Activity(unittest.TestCase):
    def test_records_newest_first_with_tool_or_model_and_decision(self):
        rows = server.audit_records(STREAMS)
        self.assertEqual([(r["agent"], r["sub"], r["kind"], r["what"], r["decision"]) for r in rows], [
            ("jira-digest-agent", "u-sa", "model", "fast", "deny"),
            ("contoso-assistant", "u-marta", "tool", "getJiraIssue", "allow"),
            ("contoso-assistant", "u-marta", "tool", "getJiraIssue", "allow")])
        self.assertEqual(rows[0]["time"], "2025-12-16 15:46:40")
        self.assertEqual(len(server.audit_records([{"stream": {}, "values": [[str(i), "x"] for i in range(150)]}])), 100)

    def test_filters_become_exact_matches_and_anything_else_is_refused(self):
        f = server.audit_filters({"agent": "contoso-assistant", "decision": "deny", "sub": ""})
        self.assertEqual(server.audit_query(f), '{service_name="lab-gateway"} | agent="contoso-assistant" | decision="deny"')
        self.assertIn("var-agent=contoso-assistant&var-decision=deny", server.dashboard_url(f))
        for bad in ({"agent": 'x" | sub=~".*'}, {"sub": "a b"}, {"decision": "maybe"}, {"agent": "x" * 129}):
            with self.assertRaises(changes.Refused):
                server.audit_filters(bad)

    def test_the_query_runs_with_the_logs_credentials_and_missing_keys_are_named(self):
        import tempfile, pathlib, unittest.mock as mock
        with tempfile.TemporaryDirectory() as d:
            old, server.GRAFANA = server.GRAFANA, pathlib.Path(d)
            try:
                (pathlib.Path(d) / "password").write_text("tok")
                self.assertEqual(server.logs_conf(), (None, None, ["logs_url", "logs_username"]))
                (pathlib.Path(d) / "logs_url").write_text("https://logs.example/\n")
                (pathlib.Path(d) / "logs_username").write_text("42")
                url, auth, missing = server.logs_conf()
                self.assertEqual((url, missing), ("https://logs.example", []))
                self.assertEqual(base64.b64decode(auth.split()[1]).decode(), "42:tok")
            finally:
                server.GRAFANA = old
        seen = {}

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a): return b'{"data": {"result": []}}'

        def fake_open(req, timeout):
            seen.update(url=req.full_url, auth=req.get_header("Authorization"))
            return Resp()
        with mock.patch.object(server.NO_REDIRECT, "open", fake_open):
            self.assertEqual(server.loki("https://l", "Basic x", '{a="b"}', now=1000000), [])
        self.assertTrue(seen["url"].startswith("https://l/loki/api/v1/query_range?query=%7Ba%3D%22b%22%7D&limit=100"))
        self.assertEqual(seen["auth"], "Basic x")


class Pages(unittest.TestCase):
    def render(self, template, **ctx):
        return server.templates.get_template(template).render(user="owner@lab", **ctx)

    def test_the_workflow_canvas_offers_every_part_to_drag(self):
        options = {"roles": ["employee"], "approvers": ["manager"], "agents": [("helper", "Helps")],
                   "tools": [("read_code", "Reads a file", "for developer")], "takes": {"read_code": [{"name": "path", "about": "Which file", "example": "a.md"}]}}
        html = self.render("workflow_new.html", options=options, error="")
        for part in ('data-kind="if"', 'data-kind="approval" data-target="manager"', 'data-kind="agent" data-target="helper"',
                     'data-kind="tool" data-target="read_code"'):
            self.assertIn(f'draggable="true" {part}', html)

        self.assertEqual(json.loads(re.search(r"data-takes='([^']*)'", html)[1]), options["takes"])
        for says in ("<small>Reads a file</small>", "<small>Helps</small>", "Waits for someone else"):
            self.assertIn(says, html)

    def test_a_copy_opens_as_a_new_workflow_with_new_steps(self):
        options = {"roles": ["employee", "manager"], "approvers": [], "agents": [], "tools": [], "takes": {}, "copies": ["code-digest"]}
        copy = server.copied_workflow("code-digest", COMMENTED, {"employee": {}, "manager": {"workflows": ["code-digest"]}})
        html = self.render("workflow_new.html", options=options, copy=copy, error="")
        steps = json.loads(re.search(r"data-flow='([^']*)'", html)[1])
        self.assertEqual([st["id"] for st in steps], [st["id"] for st in server.opened_workflow("code-digest", COMMENTED)["steps"]])
        self.assertNotIn('"was"', json.dumps(steps))
        self.assertIn('method="post" action="/workflows"', html)
        self.assertIn("<option selected>manager</option>", html)
        self.assertNotIn('name="version"', html)
        self.assertNotRegex(html, r'<input name="name"[^>]*value=')  # the person names it
        timer = server.copied_workflow("nightly", COMMENTED.replace("trigger: chat", 'trigger: {schedule: "0 2 * * *"}'), {})
        self.assertIn('value="0 2 * * *"', self.render("workflow_new.html", options=options, copy=timer, error=""))

    def test_the_canvas_opens_a_workflow_with_its_steps_and_version(self):
        options = {"roles": [], "approvers": ["manager"], "agents": [("helper", "Helps")],
                   "tools": [("read_code", "Reads a file", "for developer")], "takes": {"read_code": [{"name": "path", "about": "Which file", "example": "a.md"}]}}
        flow = server.opened_workflow("code-digest", COMMENTED)
        html = self.render("workflow_new.html", options=options, flow=flow, error="")
        self.assertIn('action="/workflows/code-digest/edit"', html)
        self.assertIn(f'name="version" value="{changes.version(COMMENTED)}"', html)
        self.assertEqual(json.loads(re.search(r"data-flow='([^']*)'", html)[1]), flow["steps"])
        self.assertIn('data-kind="approval"', html)
        for trigger, uses in (('{schedule: "0 2 * * *"}', "requester"), ("{webhook: jira}", "requester issue")):
            flow = server.opened_workflow("nightly", COMMENTED.replace("trigger: chat", f"trigger: {trigger}"))
            html = self.render("workflow_new.html", options=options, flow=flow, error="")
            self.assertIn(f'data-uses="{uses}"', html)
            self.assertNotIn('data-kind="approval"', html)  # nobody is there to decide

    def test_the_step_check_answers_from_the_catalog_and_says_when_it_cant(self):
        self.addCleanup(setattr, server, "catalog", server.catalog)
        self.addCleanup(setattr, server, "main_files", server.main_files)
        server.catalog = lambda: {"servers": [{"tools": [{"name": "read_code", "roles": ["developer"]}]}], "agents": {"helper": {"hosted": {}}, "other": {}}}
        reads = []
        server.main_files = lambda *a, **k: (reads.append(1) or {"hr"}, "")
        self.addCleanup(server._approvers.update, until=0.0)
        server._approvers["until"] = 0.0
        ask = lambda *steps: server.step_errors(json.dumps({"trigger": "chat", "steps": steps}))
        step = {"id": "a", "kind": "tool", "target": "read_code", "text": ""}
        self.assertEqual(ask(step), ({"errors": [""], "summary": "When someone asks in chat:\n1. a: calls the tool read_code, as the person who asked."}, 200))
        answer, _ = ask({**step, "target": "get_moon"}, {"id": "b", "kind": "agent", "target": "other", "text": "hi"})
        self.assertIn("unknown tool 'get_moon'", answer["errors"][0])
        self.assertIn("unknown agent 'other'", answer["errors"][1])
        self.assertEqual(len(reads), 1)  # main is read once, not at every pause in typing
        for body in ("", "[]", '{"trigger": "chat"}', '{"trigger": "x", "steps": []}', json.dumps({"trigger": "chat", "steps": [step] * 21})):
            self.assertEqual(server.step_errors(body)[1], 400, body)
        server._approvers["until"], server.main_files = 0.0, lambda *a, **k: (None, "GitHub request failed (500).")
        self.assertEqual(ask(step), ({"error": "GitHub request failed (500)."}, 503))

    def test_build_page_offers_the_parts_and_a_missing_main_is_an_error(self):
        options = {"models": ["fast"], "roles": ["hr"], "skills": ["notes"], "agents": ["helper"],
                   "tools": [("dev:read_code", "Dev", ["developer"])]}
        html = self.render("build.html", options=options, error="", cap_max=20)
        for part in ('action="/agents"', 'name="skills" value="notes"', 'name="tools" value="dev:read_code"',
                     'name="agents" value="helper"', "<option>hr</option>", 'max="20"'):
            self.assertIn(part, html)
        self.assertNotIn("<form", self.render("build.html", options=None, error="GitHub request failed (500).", cap_max=20))

    def test_creating_is_a_new_button_to_its_own_page_and_the_lists_hold_no_creation_form(self):
        agents = self.render("agents.html", agents=[], limits=[], daily=None)
        skills = self.render("skills.html", skills=[], error="")
        self.assertIn('<a class="button" href="/agents/new" id="new">', agents)
        self.assertIn('<a class="button" href="/skills/new" id="new">', skills)
        self.assertNotIn("<form", skills)
        new = self.render("skill_new.html", error="", owners=["hr"], tools=[("dev:read_code", ["developer"])], max_instructions=9)
        for part in ('action="/skills"', '<option>hr</option>', 'name="tools" value="dev:read_code"', 'maxlength="9"'):
            self.assertIn(part, new)
        self.assertNotIn("<form", self.render("skill_new.html", error="GitHub request failed (500).", owners=[], tools=[],
                                              max_instructions=9))

    def test_agents_page_lists_tools_ai_act_fields_and_budget(self):
        limits = server.budget(POLICY)
        html = self.render("agents.html", agents=server.agents(CAT, [AGENT], MODELS, limits), limits=limits,
                           daily=server.daily_tokens(POLICY))
        for want in ('id="agent-jira-digest"', "<code>getJiraIssue</code>", "<dd>Jira answers</dd>",
                     "<dd>minimal · human-on-the-loop</dd>", "<dd>2026-12-10</dd>", "60 MCP requests per minute", "owner@lab",
                     'name="tokens" min="1" step="1" value="200000"'):
            self.assertIn(want, html)

    def test_agents_page_shows_hosted_agents_with_where_and_who(self):
        up = {"spec": {"replicas": 1}, "status": {"readyReplicas": 1, "conditions": [{"type": "Available", "status": "True"}]}}
        html = self.render("agents.html", agents=server.agents(HOSTED, [], {}, [], {"contoso-assistant": up}), limits=[],
                           daily=None)
        for want in ('<span class="badge ok">ready</span> <span class="badge hosted">hosted</span>', "<dd>1/1 ready</dd>",
                     '>not deployed</span>', "<dd>no Deployment in agents</dd>", 'id="agent-contoso-assistant"', 'id="agent-contoso-coder"', '<span class="badge hosted">hosted</span>',
                     "OpenCode: <code>lab/contoso-coder</code>", "Contoso chat: <code>model contoso-assistant</code>",
                     "groups <code>developer</code> (others get 403)",
                     "the user's <code>github</code> token", "<code>cite-sources</code>", "at most 10",
                     '<a href="/agents/contoso-coder/source"'):
            self.assertIn(want, html)

    def test_base_page_links_the_favicon(self):
        html = self.render("agents.html", agents=[], limits=[], daily=None)
        self.assertIn('<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">', html)
        self.assertTrue((server.HERE / "static/favicon.svg").is_file())

    def test_users_page_lists_the_default_and_each_override(self):
        default, overrides = server.user_budgets(POLICY)
        self.assertEqual((default, overrides), (1000000, [("luis", 48000)]))
        html = self.render("users.html", default=default, overrides=overrides)
        for want in ('id="user-default"', 'value="1000000"', '<tr id="user-luis"><td>luis</td>', 'value="48000"',
                     'name="remove"'):
            self.assertIn(want, html)

    def test_mcp_page_lists_tools_by_role(self):
        html = self.render("mcp.html", servers=CAT["servers"])
        self.assertIn("<td><code>searchConfluence</code></td><td>employee</td>", html)
        tools = [{"name": "book", "roles": [], "agents": [], "params": [{"name": "start", "about": "First day", "example": "2027-02-01"}]},
                 {"name": "mine", "roles": [], "agents": [], "params": []}, {"name": "get_me", "roles": [], "agents": ["coder"], "agentOnly": True}]
        html = self.render("mcp.html", servers=[{**CAT["servers"][0], "tools": tools}])
        for want in ("<code>start</code>: First day, e.g. <code>2027-02-01</code>", "<td>nothing</td>", "<td>only agents call it</td>"):
            self.assertIn(want, html)

    def test_costs_page_shows_no_price_not_zero(self):
        rows = server.costs(SERIES, PRICES)
        html = self.render("costs.html", rows=rows, totals=server.totals(rows), windows=server.WINDOWS, error="",
                           currency="USD")
        self.assertIn('<td>120000</td><td>30000</td><td>0.0180</td>', html)
        self.assertIn('id="cost-agent-jira-digest-vision"', html)
        self.assertIn("<td>500</td><td>0</td><td>no price</td>", html)
        self.assertIn('id="total-1d">0.0500 + no price for vision<', html)

    def test_prs_pages_show_checks_and_escaped_diff(self):
        row = server.pr_row(pull(7, "portal/x"), [{"name": "guard", "conclusion": "failure"}])
        html = self.render("prs.html", prs=[row], checks=server.CHECKS, error="", repo="o/r")
        self.assertIn('<tr id="pr-7"><td><a href="/prs/7">', html)
        self.assertIn('<span class="badge warn">open</span>', html)
        self.assertIn('<td><span class="badge bad">failure</span></td></tr>', html)
        files = [{"filename": "a.yaml", "status": "modified", "additions": 1, "deletions": 1, "patch": "-x\n+<b>"}]
        html = self.render("pr.html", pr=row, files=files, checks=server.CHECKS, error="", repo="o/r")
        self.assertIn('<pre><code class="language-diff">-x\n+&lt;b&gt;</code></pre>', html)

    def test_every_page_has_the_sidebar_and_marks_its_section(self):
        self.assertEqual([server.section(p) for p in ("/", "/mcp", "/prs/7", "/nope")], ["/", "/mcp", "/prs", "/"])
        html = self.render("models.html", aliases=[], error="", currency="USD", active="/models")
        self.assertIn('href="/static/app.css"', html)
        self.assertRegex(html, r'<a href="/models" aria-current="page"><svg class="icon"[^>]*>.*?</svg>Models</a>')
        self.assertRegex(html, r'<a href="/users"><svg class="icon"[^>]*>.*?</svg>Users</a>')

    def test_users_page_lists_people_with_groups_and_machines_with_roles_and_nothing_else(self):
        realm = {"users": [
            {"username": "marta", "email": "marta@contoso.example", "firstName": "Marta", "groups": ["/employee", "/finance"],
             "credentials": [{"type": "password", "value": "s3cret"}]},
            {"username": "luis"},
            {"username": "service-account-helper", "realmRoles": ["agent-helper"]},
            {"username": "service-account-ci", "realmRoles": ["eval"]}]}
        people, machines = server.realm_users(realm, 1000, [("luis", 48)], 500,
                                                  server.group_roles("roles:\n  employee: {groups: [employee]}\n  finance-analyst: {groups: [finance]}\n  runner: {realmRoles: [r]}\n"))
        self.assertEqual(people, [{"name": "luis", "budget": 48, "override": True, "groups": [], "platform": []},
                                  {"name": "marta", "budget": 1000,
                                   "override": False, "groups": ["employee", "finance"], "platform": ["employee", "finance-analyst"]}])
        self.assertEqual(machines, [{"name": "ci", "roles": ["eval"], "budget": None},
                                    {"name": "helper", "roles": ["agent-helper"], "budget": 500}])
        html = self.render("users.html", default=1000, overrides=[("luis", 48)], people=people, machines=machines)
        self.assertRegex(html, r'id="groups-marta">.*employee</span> <span class="badge">finance</span>')
        self.assertRegex(html, r'id="platform-marta">.*employee</span> <span class="badge">finance-analyst</span>')
        self.assertIn('id="machine-helper"', html)
        for secret in ("s3cret", "contoso.example", "Marta<"):
            self.assertNotIn(secret, html)

    def test_models_page_shows_each_alias_chain_in_order_with_its_price(self):
        rows = {a["name"]: a for a in server.models(MODELS_YAML, {"fast": {"input": 0.075, "output": 0.3}})}
        self.assertEqual(sorted(rows), ["coder", "fast"])
        self.assertEqual(rows["fast"]["notes"], "fast's own note.")
        self.assertEqual(rows["fast"]["chain"], [
            {"name": "groq-a", "provider": "Groq", "model": "a-20b", "evicted": "30s", "notes": ""},
            {"name": "or-b", "provider": "Openrouter", "model": "b-free", "evicted": "-",
             "notes": "OpenRouter: 50 requests/day."}])
        html = self.render("models.html", aliases=list(rows.values()), error="", currency="USD")
        self.assertIn('id="price-fast">in 0.075 · out 0.3<', html)
        self.assertIn('<li id="alias-fast-1"><strong>groq-a</strong>', html)
        self.assertIn('id="price-coder">no price<', html)

    def test_source_page_shows_each_line_with_its_meaning_and_the_commit_link(self):
        lines = explain.explain("tools:\n  - {roles: [<a>]}\n", {}, {"tools.roles": "Who may call it."})
        html = self.render("source.html", kind="mcp", name="hr", error="", lines=lines,
                           file={"path": "tenants/contoso/tools/hr.yaml", "commit": "abcdef123", "url": "https://x/blob/abcdef123"})
        self.assertIn('<a href="https://x/blob/abcdef123">abcdef1 on GitHub</a>', html)
        self.assertIn('<pre><code class="language-yaml">  - {roles: [&lt;a&gt;]}</code></pre></td><td>roles: Who may call it.</td>',
                      html)

    def test_skills_page_lists_each_skill_with_its_tools_and_agents_and_its_source_is_404_unless_listed(self):
        inv = ("agents: {}\nskills:\n  notes: {owner: hr, tier: internal}\n"
               "  idle: {owner: ops, tier: external}\n")
        texts = {server.changes.mcp.INVENTORY: inv,
                 "tenants/contoso/agents/skills/notes/SKILL.md": "---\nname: notes\ndescription: Take <notes>\ntools: [dev:read_code]\n---\nText\n",
                 "tenants/contoso/agents/skills/idle/SKILL.md": "no front matter\n"}
        rows = server.skill_rows(texts, {"helper": {"hosted": {"skills": ["notes"]}}, "digest": {}})
        html = self.render("skills.html", skills=rows, error="")
        self.assertIn('<article id="skill-notes">', html)
        self.assertIn("Take &lt;notes&gt;", html)
        self.assertIn("<dt>Owner</dt><dd>hr</dd>", html)
        self.assertIn("<code>dev:read_code</code>", html)
        self.assertIn("<dt>Used by</dt><dd><code>helper</code> </dd>", html)
        self.assertIn("<dd>no agent</dd>", html)

        class Snap:
            blobs = {"tenants/contoso/agents/skills/notes/SKILL.md": 1, "tenants/contoso/agents/skills/other/SKILL.md": 1}
            read = staticmethod(lambda path: inv)
        self.assertEqual(server.catalog_file(Snap, "skills", "notes"), ("tenants/contoso/agents/skills/notes/SKILL.md", "skill", True))
        for name in ("other", "idle", "gone", "../x", "Notes"):
            self.assertIsNone(server.catalog_file(Snap, "skills", name), name)

    def test_status_page_links_checks_and_lists_flux_objects(self):
        ci = server.ci_results({"sha": "abcdef0123", "statuses": [{"context": "vm-smoke", "state": "error"}]},
                               [{"conclusion": "success", "html_url": "https://x/runs/9", "head_sha": "abcdef0123"}])
        html = self.render("status.html", flux=server.flux_rows({"HelmRelease": [HR]}), ci=ci, error="")
        self.assertIn('<tr id="ci-vm-smoke"><td><a href="https://github.com/', html)
        self.assertIn('<span class="badge bad">error</span>', html)
        self.assertIn('<tr id="ci-edge-check"><td><a href="https://x/runs/9">Edge check</a>', html)
        self.assertIn('<tr id="flux-helmrelease-kagent"><td>HelmRelease</td>', html)
        self.assertIn("upgrade &lt;failed&gt;", html)

    def test_activity_page_lists_records_filters_and_the_dashboard_link(self):
        f = server.audit_filters({"decision": "deny"})
        html = self.render("activity.html", rows=server.audit_records(STREAMS), filters=f, error="",
                           dashboard=server.dashboard_url(f))
        self.assertIn('<tr id="call-1"><td>2025-12-16 15:46:40</td><td>jira-digest-agent</td>', html)
        self.assertIn('<span class="badge bad">deny</span>', html)
        self.assertIn('tool <code>getJiraIssue</code>', html)
        self.assertIn('<option value="deny" selected>', html)
        self.assertIn('/d/lab-agent-activity?var-decision=deny', html)

    def test_workflow_runs_page_lists_each_run_with_its_steps(self):
        rows = [{"id": "ab12", "workflow": "leave-request", "trigger": "chat", "status": "done", "time": "2027-01-11 10:00:00",
                 "requester": "marta", "approver": "luis",
                 "steps": [{"id": "approval", "kind": "approval", "status": "approved", "result": "Leave <b>"},
                           {"id": "book", "kind": "tool book_absence", "status": "failed", "result": "boom"}]}]
        html = self.render("workflow_runs.html", rows=rows, error="")
        self.assertIn('<details id="run-ab12">', html)
        self.assertIn("approved by luis", html)
        self.assertIn('<span class="badge bad">failed</span>', html)
        self.assertIn("Leave &lt;b&gt;", html)
        self.assertIn("No runs.", self.render("workflow_runs.html", rows=[], error=""))

    def test_workflow_runs_come_from_the_runner_and_an_error_is_shown(self):
        class Opener:
            def __init__(self, body): self.body = body
            def open(self, req, timeout=0):
                if isinstance(self.body, Exception):
                    raise self.body
                return io.BytesIO(json.dumps(self.body).encode())
        keep = server.NO_REDIRECT
        self.addCleanup(setattr, server, "NO_REDIRECT", keep)
        server.NO_REDIRECT = Opener({"runs": [{"id": "x"}]})
        self.assertEqual(server.workflow_runs(), [{"id": "x"}])
        server.NO_REDIRECT = Opener(OSError("down"))
        with self.assertRaises(OSError):
            server.workflow_runs()

    def test_markup_is_escaped(self):
        html = self.render("agents.html", agents=[{"name": "<x>", "tools": [], "budget": []}], limits=[])
        self.assertNotIn("<x>", html)


if __name__ == "__main__":
    unittest.main()
