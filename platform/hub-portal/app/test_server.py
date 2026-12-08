import unittest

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

    def test_markup_is_escaped(self):
        html = self.render("agents.html", agents=[{"name": "<x>", "tools": [], "budget": []}], limits=[])
        self.assertNotIn("<x>", html)


if __name__ == "__main__":
    unittest.main()
