"""Checks the Contoso Iberia fixtures. Stdlib only; run from anywhere:

    python3 -m unittest discover -s tenants/contoso/systems/fake-contoso -p 'test_*.py'
"""

import datetime
import json
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JIRA = HERE / "jira.json"
PAGES = HERE / "pages"

FIELDS = {"key": str, "summary": str, "description": str, "type": str, "status": str,
          "labels": list, "mine": bool, "created": str}
STATUSES = {"To Do", "In Progress", "Done"}
SPACES = {"HR", "IT", "FIN"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
ALLOWED_DOMAIN = "contoso-iberia.example"
# Words that only appear in Spanish text; a ticket with these and none of the English ones is Spanish-only.
ES = {"el", "la", "los", "las", "de", "del", "que", "mi", "para", "con", "una", "desde", "puedo", "necesito"}
EN = {"the", "and", "to", "my", "for", "with", "is", "please", "from", "need"}


def load_jira():
    return json.loads(JIRA.read_text(encoding="utf-8"))


def parse_page(path):
    """Return (front matter dict, body) for a page; front matter is `key: value` lines between `---`."""
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        raise AssertionError(f"{path}: no front matter")
    meta = dict(line.split(": ", 1) for line in m.group(1).splitlines())
    return meta, m.group(2)


def load_pages():
    return {p: parse_page(p) for p in sorted(PAGES.glob("*/*.md"))}


def iso_date(s):
    return datetime.date.fromisoformat(s)


def words(text):
    return set(re.findall(r"[a-záéíóúñü]+", text.lower()))


class Jira(unittest.TestCase):
    def setUp(self):
        self.tickets = load_jira()
        self.vpn = [t for t in self.tickets if "vpn" in t["labels"]]

    def test_schema(self):
        self.assertTrue(25 <= len(self.tickets) <= 30, len(self.tickets))
        for t in self.tickets:
            self.assertEqual(set(t), set(FIELDS), t.get("key"))
            for k, typ in FIELDS.items():
                self.assertIsInstance(t[k], typ, f"{t['key']}.{k}")
            self.assertIn(t["status"], STATUSES, t["key"])
            self.assertTrue(all(isinstance(l, str) and l for l in t["labels"]), t["key"])
            self.assertTrue(t["summary"].strip() and t["description"].strip(), t["key"])
            iso_date(t["created"])

    def test_keys_in_sequence(self):
        self.assertEqual([t["key"] for t in self.tickets],
                         [f"ITS-{i}" for i in range(1, len(self.tickets) + 1)])

    def test_summaries_unique(self):
        summaries = [t["summary"] for t in self.tickets]
        self.assertEqual(len(summaries), len(set(summaries)))

    def test_vpn_coverage(self):
        open_ = lambda t: t["status"] != "Done"
        self.assertGreaterEqual(len(self.vpn), 5)
        self.assertGreaterEqual(sum(t["mine"] and open_(t) for t in self.vpn), 2)
        self.assertGreaterEqual(sum(t["mine"] and not open_(t) for t in self.vpn), 1)
        self.assertGreaterEqual(sum(not t["mine"] and open_(t) for t in self.vpn), 1)

    def test_laptop_and_access_requests(self):
        self.assertGreaterEqual(sum("laptop" in t["labels"] and t["type"] == "Service Request" for t in self.tickets), 2)
        self.assertGreaterEqual(sum("access" in t["labels"] and t["type"] == "Access Request" for t in self.tickets), 2)

    def test_spanish_only_and_english(self):
        def lang(t):
            w = words(t["summary"] + " " + t["description"])
            return ("es" if w & ES else "") + ("en" if w & EN else "")
        langs = [lang(t) for t in self.tickets]
        self.assertIn("es", langs, "no Spanish-only ticket")
        self.assertIn("en", langs, "no English-only ticket")


class Pages(unittest.TestCase):
    def setUp(self):
        self.pages = load_pages()
        self.by_slug = {f"{p.parent.name}/{p.stem}": m for p, (m, _) in self.pages.items()}

    def test_front_matter(self):
        self.assertGreaterEqual(len(self.pages), 10)
        for p, (meta, body) in self.pages.items():
            self.assertEqual(set(meta), {"title", "space", "updated"}, p)
            self.assertIn(meta["space"], SPACES, p)
            self.assertEqual(meta["space"], p.parent.name, f"{p}: space differs from folder")
            iso_date(meta["updated"])
            self.assertRegex(p.stem, r"^[a-z0-9]+(-[a-z0-9]+)*$", p)
            self.assertIn(f"# {meta['title']}\n", body, f"{p}: first heading should be the title")

    def test_titles_unique(self):
        titles = [m["title"] for m, _ in self.pages.values()]
        self.assertEqual(len(titles), len(set(titles)))

    def test_required_pages(self):
        for slug in ["HR/vacation-policy", "HR/remote-work-policy", "IT/vpn-runbook",
                     "IT/how-to-request-a-laptop", "FIN/q3-forecast"]:
            self.assertIn(slug, self.by_slug)
        self.assertEqual(self.by_slug["IT/how-to-request-a-laptop"]["title"], "How to request a laptop")

    def test_conflicting_vpn_pages(self):
        old, new = self.by_slug["IT/vpn-access-2023"], self.by_slug["IT/vpn-runbook"]
        self.assertLess(iso_date(old["updated"]), iso_date(new["updated"]))
        old_body = parse_page(PAGES / "IT/vpn-access-2023.md")[1]
        new_body = parse_page(PAGES / "IT/vpn-runbook.md")[1]
        # The conflict: split tunnelling for Teams is forbidden in the old page, enabled in the new one.
        self.assertIn("Split tunnelling is not allowed", old_body)
        self.assertIn("Split tunnelling is enabled for Teams", new_body)

    def test_markdown_subset(self):
        """Only headings, paragraphs, `- ` bullets and simple tables, so the loader's converter stays small."""
        bad = re.compile(r"^(```|~~~|>|\d+[.)] |[*+] |\s+[-*+] |<|!\[|    \S)|\[[^\]]*\]\(")
        for p, (_, body) in self.pages.items():
            for n, line in enumerate(body.splitlines(), 1):
                self.assertIsNone(bad.search(line), f"{p}:{n}: {line!r}")
                if line.startswith("#"):
                    self.assertRegex(line, r"^#{1,3} \S", f"{p}:{n}")


class Privacy(unittest.TestCase):
    def test_only_fake_emails(self):
        files = [JIRA, *sorted(PAGES.glob("*/*.md"))]
        for f in files:
            for m in EMAIL.finditer(f.read_text(encoding="utf-8")):
                self.assertEqual(m.group(1).lower(), ALLOWED_DOMAIN, f"{f}: {m.group(0)}")


if __name__ == "__main__":
    unittest.main()
