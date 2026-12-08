import base64
import json
import unittest

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import server

CAT = {"servers": [{"target": "atlassian", "title": "Atlassian Rovo", "description": "Jira", "owner": "it",
                    "tier": "external", "dataClass": "internal", "auth": "Secret `atlassian-mcp`",
                    "tools": [{"name": "getJiraIssue", "access": "read", "roles": ["employee", "agent-jira-digest"],
                               "agents": ["contoso-assistant", "jira-digest"]},
                              {"name": "searchConfluence", "access": "read", "roles": ["employee"],
                               "agents": ["contoso-assistant"]}]}],
       "agents": {"jira-digest": {"owner": "ai-platform", "tier": "internal"}}}
POLICY = {"spec": {"traffic": {"rateLimit": {"conditional": [
    {"condition": 'has(jwt.realm_access) && request.path.startsWith("/mcp")',
     "policy": {"local": [{"key": "jwt.sub", "requests": 60, "unit": "Minutes"}]}},
    {"condition": "has(jwt.realm_access)",
     "policy": {"local": [{"key": "jwt.sub", "tokens": 8334, "burst": 191666, "unit": "Hours"}]}}]}}}}
AGENT = {"metadata": {"name": "jira-digest"}, "spec": {"declarative": {"modelConfig": "jira-digest-model"}},
         "status": {"conditions": [{"type": "Ready", "status": "True"}]}}
MODELS = {"jira-digest-model": {"spec": {"model": "fast"}}}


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
        self.assertEqual((row["identity"], row["budget"], row["model"], row["ready"], row["owner"]),
                         ("the caller's", [], "-", "-", "-"))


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

    def test_installation_token_is_read_only_and_reused_until_near_expiry(self):
        calls = []

        def fake(path, token, method="GET", body=None):
            calls.append((path, method, body, token.count(".")))
            return {"token": "ghs_x", "expires_at": "2099-01-01T00:00:00Z"}
        self.addCleanup(setattr, server, "gh_request", server.gh_request)
        server.gh_request = fake
        server._token.update(value="", until=0)
        conf = ("1", "42", PEM)
        self.assertEqual((server.installation_token(conf), server.installation_token(conf)), ("ghs_x", "ghs_x"))
        self.assertEqual(calls, [("/app/installations/42/access_tokens", "POST",
                                  {"repositories": ["ai-platform-lab"],
                                   "permissions": {"pull_requests": "read", "checks": "read"}}, 2)])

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


class Pages(unittest.TestCase):
    def render(self, name, **ctx):
        return server.templates.get_template(name).render(user="owner@lab", **ctx)

    def test_agents_page_lists_tools_and_budget(self):
        limits = server.budget(POLICY)
        html = self.render("agents.html", agents=server.agents(CAT, [AGENT], MODELS, limits), limits=limits)
        for want in ('id="agent-jira-digest"', "<code>getJiraIssue</code>", "60 MCP requests per minute", "owner@lab"):
            self.assertIn(want, html)

    def test_mcp_page_lists_tools_by_role(self):
        html = self.render("mcp.html", servers=CAT["servers"])
        self.assertIn("<td><code>searchConfluence</code></td><td>employee</td>", html)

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
        self.assertIn("<td>open</td>\n      <td>-</td><td>-</td><td>failure</td>", html)
        files = [{"filename": "a.yaml", "status": "modified", "additions": 1, "deletions": 1, "patch": "-x\n+<b>"}]
        html = self.render("pr.html", pr=row, files=files, checks=server.CHECKS, error="", repo="o/r")
        self.assertIn("<pre><code>-x\n+&lt;b&gt;</code></pre>", html)

    def test_markup_is_escaped(self):
        html = self.render("agents.html", agents=[{"name": "<x>", "tools": [], "budget": []}], limits=[])
        self.assertNotIn("<x>", html)


if __name__ == "__main__":
    unittest.main()
