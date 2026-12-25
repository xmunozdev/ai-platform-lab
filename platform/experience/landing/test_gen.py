"""The landing page stays true to the repo: generated, every public hostname listed, no secrets."""
import pathlib
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gen  # noqa: E402
import mcp  # noqa: E402
import walkthrough  # noqa: E402


class LandingPage(unittest.TestCase):
    def test_page_is_current_and_sites_list_every_public_hostname(self):
        self.assertEqual(gen.main(["--check"]), 0, "run python3 platform/experience/landing/gen.py and commit")

    def test_a_public_hostname_without_a_site_is_reported(self):
        with mock.patch.object(gen, "public_hosts", return_value={"new.lab.xmunoz.dev", "lab.xmunoz.dev"}):
            self.assertEqual(gen.problems(), ["public hostname new.lab.xmunoz.dev has no site in platform/experience/landing/sites.yaml"])

    def test_an_unknown_role_is_reported(self):
        sites = gen.load_sites() + [{"name": "X", "url": "https://lab.xmunoz.dev/x", "about": "", "enterprise": "",
                                     "access": {"roles": ["no-such-role"]}}]
        with mock.patch.object(gen, "load_sites", return_value=sites):
            self.assertIn("sites.yaml: X: unknown role 'no-such-role'", gen.problems())

    def test_every_contoso_person_is_listed_with_their_roles_and_no_password(self):
        page = gen.page()
        for user, roles in gen.people()[0]:
            row = re.search(rf"<tr><td><code>{re.escape(user)}</code></td><td[^>]*>(.*?)</td>", page)
            self.assertTrue(row, user)
            self.assertEqual(re.findall(r"<code>([^<]+)</code>", row.group(1)), roles)
        self.assertNotRegex(page.lower(), r"password|secret|@lab\.xmunoz\.dev|\$\{contoso")

    def test_the_walkthrough_calls_only_tools_the_persons_groups_allow(self):
        users, tools = dict(gen.people()[0]), mcp.own_tools(mcp.load_all())
        text = gen.page()
        for person, tool in (("marta", "get_my_absences"), ("ana", "get_team_absences")):
            path = re.search(rf'<ol class="path" id="walk-{person}">.*?</ol>', text, re.S)[0]
            called = re.findall(r"calls <code>([^<]+)</code>", path)
            self.assertEqual(called, [tool])
            self.assertTrue(set(next(t["roles"] for t in tools if t["name"] == tool)) & set(users[person]))
            for t in tools:
                if t["name"] in path:
                    self.assertTrue(set(t["roles"]) & set(users[person]), f"{person} is shown {t['name']}")

    def test_the_walkthrough_answers_marta_with_her_own_absences_and_ana_with_every_teams(self):
        answer = lambda person: re.search(rf'id="walk-{person}">.*?<div class="say">(.*?)</div>', gen.page(), re.S)[1]
        self.assertEqual(re.findall(r"<li>([^:]+):", answer("marta")), ["Marta Lopez"])
        self.assertEqual(re.findall(r"<li>([^:]+):", answer("ana")), ["Marta Lopez", "Elena Navarro"])

    def test_a_group_or_a_tools_roles_change_the_walkthrough(self):
        tools = mcp.own_tools(mcp.load_all())
        moved = walkthrough.section([("marta", ["employee", "hr"]), ("ana", ["employee"])], tools)
        self.assertIn("get_team_absences", re.findall(r"calls <code>([^<]+)</code>", moved)[0])
        self.assertEqual(re.findall(r"calls <code>([^<]+)</code>", moved)[1], "get_my_absences")
        closed = [dict(t, roles=[]) for t in tools]
        self.assertIn("no tool to call", walkthrough.section(gen.people()[0], closed))


if __name__ == "__main__":
    unittest.main()
