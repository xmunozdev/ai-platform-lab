"""The landing page stays true to the repo: generated, every public hostname listed, no secrets."""
import pathlib
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gen  # noqa: E402


class LandingPage(unittest.TestCase):
    def test_page_is_current_and_sites_list_every_public_hostname(self):
        self.assertEqual(gen.main(["--check"]), 0, "run python3 platform/landing/gen.py and commit")

    def test_a_public_hostname_without_a_site_is_reported(self):
        with mock.patch.object(gen, "public_hosts", return_value={"new.lab.xmunoz.dev", "lab.xmunoz.dev"}):
            self.assertEqual(gen.problems(), ["public hostname new.lab.xmunoz.dev has no site in platform/landing/sites.yaml"])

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

    def test_only_the_grafana_value_is_substituted(self):
        self.assertEqual(set(re.findall(r"\$\{[^}]*\}", gen.page())), {gen.GRAFANA})


if __name__ == "__main__":
    unittest.main()
