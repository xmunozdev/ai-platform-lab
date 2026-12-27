"""Who may call which /mcp tool: the gateway's generated CEL rules evaluated for every platform role and client.

The rules run on cel-rust, the engine agentgateway forks. As in the gateway, a tool is allowed when some
rule is true, and a rule that errors (a claim the token lacks) is not true.
"""
import copy
import pathlib
import sys
import unittest
from collections.abc import Iterable, Iterator
from typing import Any, ClassVar

import cel
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "platform/catalog"))
import mcp  # noqa: E402
from mcp import Entry, Roles  # noqa: E402

# The only groups that may ever hold these tools, whatever tenants/contoso/roles.yaml says. Every write tool
# and every tool on a confidential server is here; ANYONE is a tool that shows or changes only the caller's own.
ANYONE = None
CONFINED: dict[str, set[str] | None] = {
    "get_my_absences": ANYONE,
    "get_team_absences": {"manager", "hr"},
    "get_salary_bands": {"hr", "finance"},
    "book_absence": {"manager", "hr"},
    "approve": ANYONE,  # each approval step names the role that may decide it
    "reject": ANYONE,
    "request_leave": ANYONE,  # for oneself, and nothing is booked before an approval
    "create_branch": {"developer"},
    "create_or_update_file": {"developer"},
    "push_files": {"developer"},
    "create_pull_request": {"developer"},
}
PERSON = "lab-cli"  # a client that is neither a hosted agent nor the workflow runner


def compiled(expressions: Iterable[str]) -> list[Any]:
    return [cel.compile(e) for e in expressions]


def allowed(rules: list[Any], tool: str, token: Entry) -> bool:
    def true(rule: Any) -> bool:
        try:
            return rule.execute({"mcp": {"tool": {"name": tool}}, "jwt": token}) is True
        except Exception:  # the gateway counts any evaluation error as no match
            return False
    return any(true(r) for r in rules)


class GatewayRulesTests(unittest.TestCase):
    servers: ClassVar[list[Entry]]
    hosted: ClassVar[list[str]]
    roles: ClassVar[Roles]
    rules: ClassVar[list[Any]]
    clients: ClassVar[list[str]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.servers = mcp.load_all(ROOT)
        cls.hosted = [n for n, e in mcp.load_inventory(ROOT)["agents"].items() if e.get("hosted")]
        cls.roles = yaml.safe_load((ROOT / mcp.ROLES).read_text())["roles"]
        policy = yaml.safe_load((ROOT / mcp.MANIFESTS / "tool-allowlist.yaml").read_text())
        cls.rules = compiled(policy["spec"]["backend"]["mcp"]["authorization"]["policy"]["matchExpressions"])
        cls.clients = [PERSON, mcp.WORKFLOW_CLIENT, *cls.hosted]

    def identities(self) -> Iterator[Entry]:
        """Tokens' role claims: one per group and realm role of tenants/contoso/roles.yaml."""
        for r in self.roles.values():
            yield from ({"groups": [g]} for g in r.get("groups", []))
            yield from ({"realm_access": {"roles": [x]}} for x in r.get("realmRoles", []))

    def granted(self, tool: str, claims: Entry) -> bool:
        """tenants/contoso/roles.yaml's answer for a token's role claims."""
        groups, realm = set(claims.get("groups", [])), set(claims.get("realm_access", {}).get("roles", []))
        return any(tool in r.get("tools", []) and (groups & set(r.get("groups", [])) or realm & set(r.get("realmRoles", [])))
                   for r in self.roles.values())

    def client_may(self, server: Entry, tool: Entry, azp: str) -> bool:
        """The catalog's answer for the client: a hosted agent only calls its own tools, an agent-only
        server only its agents, an after-approval tool only the workflow runner."""
        if mcp.after_approval(tool):
            return azp == mcp.WORKFLOW_CLIENT
        return azp in tool["agents"] if azp in self.hosted or mcp.agent_only(server) else True

    def test_every_role_and_client_may_call_exactly_the_catalogs_tools(self) -> None:
        wrong, yes, no = [], 0, 0
        for claims in self.identities():
            for azp in self.clients:
                for s in self.servers:
                    for t in s["tools"]:
                        want = self.granted(t["name"], claims) and self.client_may(s, t, azp)
                        yes, no = yes + want, no + (not want)
                        if allowed(self.rules, t["name"], {"azp": azp, **claims}) != want:
                            wrong.append(f"{claims} via {azp}: {t['name']} should be {'allowed' if want else 'denied'}")
        self.assertEqual(wrong, [])
        self.assertTrue(yes and no, "the table holds no allowed or no denied cell")

    def test_a_token_without_a_known_role_or_an_unlisted_tool_is_denied(self) -> None:
        group = next(g for r in self.roles.values() for g in r.get("groups", []))
        # A group's name as a realm role, and the reverse, grant nothing either.
        realm = next(x for r in self.roles.values() for x in r.get("realmRoles", []))
        unknown: tuple[Entry, ...] = ({}, {"groups": []}, {"groups": ["nobody"]}, {"realm_access": {}},
                                      {"realm_access": {"roles": [group]}}, {"groups": [realm]})
        for claims in unknown:
            got = [t["name"] for t in mcp.tools(self.servers) if allowed(self.rules, t["name"], {"azp": PERSON, **claims})]
            self.assertEqual(got, [], claims)
        # No client claim: a rule that asks for the client fails closed.
        self.assertFalse(allowed(self.rules, "getJiraIssue", {"groups": [group]}))
        everything = {"azp": PERSON, "groups": [g for r in self.roles.values() for g in r.get("groups", [])]}
        self.assertTrue(allowed(self.rules, "getJiraIssue", everything))
        self.assertFalse(allowed(self.rules, "createJiraIssue", everything))

    def outside(self, rules: list[Any], roles: Roles) -> list[str]:
        """The CONFINED tools some group outside their list may call through some client."""
        groups = {g for r in roles.values() for g in r.get("groups", [])}
        return sorted(f"{tool}: {g}" for tool, only in CONFINED.items() if only is not ANYONE for g in groups - only
                      if any(allowed(rules, tool, {"azp": azp, "groups": [g]}) for azp in self.clients))

    def test_confined_tools_stay_with_their_groups(self) -> None:
        self.assertEqual(self.outside(self.rules, self.roles), [],
                         "tenants/contoso/roles.yaml gives a confined tool to another group (CONFINED in this file is the limit)")

    def test_giving_every_employee_salary_bands_breaks_the_limit(self) -> None:
        servers, roles = copy.deepcopy(self.servers), mcp.load_roles(ROOT)
        roles["employee"]["tools"].append("get_salary_bands")
        mcp.grant_roles(servers, roles)
        rules = compiled(yaml.safe_load("\n".join(mcp.allowlist(servers, self.hosted)))["matchExpressions"])
        self.assertEqual(self.outside(rules, roles), ["get_salary_bands: employee"])

    def test_every_write_or_confidential_tool_has_a_limit(self) -> None:
        must = {t["name"] for s in self.servers for t in s["tools"] if t["access"] == "write" or s["dataClass"] == "confidential"}
        self.assertEqual(must - set(CONFINED), set(), "add them to CONFINED")
        self.assertEqual(set(CONFINED) - {t["name"] for t in mcp.tools(self.servers)}, set(), "no such tool in the MCP catalog")


if __name__ == "__main__":
    unittest.main()
