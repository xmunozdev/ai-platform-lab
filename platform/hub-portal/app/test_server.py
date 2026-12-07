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

    def test_markup_is_escaped(self):
        html = self.render("agents.html", agents=[{"name": "<x>", "tools": [], "budget": []}], limits=[])
        self.assertNotIn("<x>", html)


if __name__ == "__main__":
    unittest.main()
