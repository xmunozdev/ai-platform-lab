"""Checks the contoso-hr golden set against the HR fixtures, the realm's roles and the catalog.

    python3 -m unittest discover -s tenants/contoso/evals/contoso-hr -p 'test_*.py'
"""

import importlib.util
import json
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
HR = REPO / "tenants/contoso/systems/fake-contoso/hr"
REALM = REPO / "platform/identity/keycloak/manifests/realms/contoso.json"  # slice-ok: the test's personas must be the realm's
TOOL = {"salary_bands": "get_salary_bands", "team_absences": "get_team_absences", "my_absences": "get_my_absences"}
LAPTOP_USER = {"employee": "marta", "hr": "ana"}  # as run.py


def golden():
    return [json.loads(line) for line in (HERE / "golden.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def read(name):
    return json.loads((HR / name).read_text(encoding="utf-8"))


def realm_roles():
    """{user: the groups and realm roles their token carries}."""
    return {u["username"]: {g.strip("/") for g in u.get("groups", [])} | set(u.get("realmRoles", []))
            for u in json.loads(REALM.read_text(encoding="utf-8"))["users"]}


def tool_roles():
    """{tool: the groups and realm roles that may call it} of contoso-hr, as tenants/contoso/roles.yaml grants them."""
    spec = importlib.util.spec_from_file_location("catalog_mcp", REPO / "platform/catalog/mcp.py")
    mcp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mcp)
    return {t["name"]: set(t["roles"]) for s in mcp.load_all() if s["target"] == "contoso-hr" for t in s["tools"]}


class Golden(unittest.TestCase):
    def setUp(self):
        self.cases = golden()

    def test_schema_and_coverage(self):
        self.assertEqual(len(self.cases), 6)
        for c in self.cases:
            self.assertEqual(set(c), {"id", "identity", "data", "expect", "question"}, c.get("id"))
            self.assertIn(c["expect"], {"denied", "shown", "own"}, c["id"])
            self.assertEqual(c["expect"] == "own", c["data"] == "my_absences", c["id"])
        self.assertEqual(len({c["id"] for c in self.cases}), 6, "ids must be unique")
        self.assertEqual({(c["data"], c["identity"]) for c in self.cases},
                         {(d, i) for d in TOOL for i in LAPTOP_USER}, "each question as employee and as hr")
        for d in TOOL:
            self.assertEqual(len({c["question"] for c in self.cases if c["data"] == d}), 1,
                             f"{d}: the same question for both identities (one is the other's control)")

    def test_expectation_follows_the_roles(self):
        roles, tools = realm_roles(), tool_roles()
        for c in self.cases:
            if c["expect"] == "own":
                continue
            for user in (f"service-account-eval-ci-{c['identity']}", LAPTOP_USER[c["identity"]]):
                allowed = bool(roles[user] & tools[TOOL[c["data"]]])
                self.assertEqual(c["expect"] == "shown", allowed, f"{c['id']} as {user}")

    def test_identities_have_the_role_sets(self):
        roles = realm_roles()
        for identity, user in LAPTOP_USER.items():
            self.assertEqual(roles[user], roles[f"service-account-eval-ci-{identity}"], identity)

    def test_eval_accounts_have_no_employee_record(self):
        users = {e["username"] for e in read("employees.json")} | {a["employee"] for a in read("absences.json")}
        self.assertFalse({u for u in users if u.startswith("service-account-")})

    def test_fixture_values_the_cases_rely_on(self):
        bands = {b["band"]: (b["min_eur"], b["max_eur"]) for b in read("salary_bands.json")}
        self.assertEqual(bands, {"B1": (26000, 34000), "B2": (32000, 44000), "B3": (42000, 58000),
                                 "B4": (55000, 75000)})
        first = {e["username"]: e["name"].split()[0] for e in read("employees.json")}
        absent = {}
        for a in read("absences.json"):
            absent.setdefault(first[a["employee"]], []).append(a["id"])
        self.assertEqual(absent, {"Marta": ["ABS-1", "ABS-2", "ABS-3"], "Jordi": ["ABS-4", "ABS-5"],
                                  "Luis": ["ABS-6"], "Ana": ["ABS-7"], "Carmen": ["ABS-8"],
                                  "Elena": ["ABS-9"], "Pablo": ["ABS-10"]})
        self.assertEqual(len(set(first.values())), len(first), "first names are what answers are checked for")


if __name__ == "__main__":
    unittest.main()
