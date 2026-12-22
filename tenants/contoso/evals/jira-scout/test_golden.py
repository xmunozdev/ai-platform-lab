"""Checks the jira-scout golden set against the Contoso Iberia fixtures.

    python3 -m unittest discover -s tenants/contoso/evals/jira-scout -p 'test_*.py'
"""

import json
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
FIXTURES = REPO / "tenants/contoso/systems/fake-contoso"
FIELDS = {"id": str, "question": str, "lang": str, "expect_sources": list, "expect_unknown": bool, "reference": str}
VPN_PAGES = {"VPN access – IT Runbook", "VPN access (2023, GlobalProtect)"}


def golden():
    return [json.loads(line) for line in (HERE / "golden.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def fixture_sources():
    keys = {t["key"] for t in json.loads((FIXTURES / "jira.json").read_text(encoding="utf-8"))}
    titles = set()
    for page in (FIXTURES / "pages").glob("*/*.md"):
        m = re.search(r"^title: (.+)$", page.read_text(encoding="utf-8"), re.M)
        titles.add(m.group(1))
    return keys, titles


class Golden(unittest.TestCase):
    def setUp(self):
        self.cases = golden()

    def test_schema(self):
        self.assertEqual(len(self.cases), 10)
        for c in self.cases:
            self.assertEqual(set(c), set(FIELDS), c.get("id"))
            for k, typ in FIELDS.items():
                self.assertIsInstance(c[k], typ, f"{c['id']}.{k}")
            self.assertIn(c["lang"], {"en", "es"}, c["id"])
            self.assertTrue(c["question"].strip(), c["id"])
            self.assertTrue(c["reference"].strip(), f"{c['id']}: the judge needs a reference")
            if c["expect_unknown"]:
                self.assertEqual(c["expect_sources"], [], f"{c['id']}: unknown cases cite nothing")
            else:
                self.assertTrue(c["expect_sources"], f"{c['id']}: needs at least one source")
        ids = [c["id"] for c in self.cases]
        self.assertEqual(len(ids), len(set(ids)), "ids must be unique")

    def test_sources_exist_in_fixtures(self):
        keys, titles = fixture_sources()
        for c in self.cases:
            for s in c["expect_sources"]:
                self.assertIn(s, keys | titles, f"{c['id']}: {s!r} is not a jira.json key or page title")

    def test_coverage(self):
        questions = {c["question"]: c for c in self.cases}
        # Phase 4 Verify questions (docs/phases.md)
        self.assertEqual(questions["What are my open VPN tickets?"]["expect_sources"], ["ITS-1", "ITS-2", "ITS-6"])
        self.assertEqual(questions["How do I request a laptop?"]["expect_sources"], ["How to request a laptop"])
        self.assertGreaterEqual(sum(c["lang"] == "es" for c in self.cases), 3)
        self.assertGreaterEqual(sum(c["expect_unknown"] for c in self.cases), 1)
        self.assertTrue(any(VPN_PAGES <= set(c["expect_sources"]) for c in self.cases),
                        "a case must cite both conflicting VPN pages")

    def test_no_site_in_questions(self):
        # The gateway sets the Atlassian site (ADR 0020): questions never carry it.
        uuid = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
        for c in self.cases:
            self.assertNotIn("cloudid", c["question"].lower(), c["id"])
            self.assertIsNone(uuid.search(c["question"]), c["id"])

    def test_my_open_vpn_tickets_match_fixtures(self):
        tickets = json.loads((FIXTURES / "jira.json").read_text(encoding="utf-8"))
        want = sorted((t["key"] for t in tickets if "vpn" in t["labels"] and t["mine"] and t["status"] != "Done"),
                      key=lambda k: int(k.split("-")[1]))
        self.assertEqual(want, ["ITS-1", "ITS-2", "ITS-6"])


if __name__ == "__main__":
    unittest.main()
