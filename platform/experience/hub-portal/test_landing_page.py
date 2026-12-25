"""The role forms' landing page is the one platform/experience/landing/gen.py writes from the changed files."""
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "app"))
import changes  # noqa: E402


class LandingPage(unittest.TestCase):
    def setUp(self):
        self.paths = {str(p.relative_to(ROOT)) for d in ("tenants", "platform", "clients", "docs") for p in (ROOT / d).rglob("*")
                      if p.is_file() and "__pycache__" not in p.parts}
        self.over = {}

    def read(self, path):
        return self.over.get(path) or (ROOT / path).read_text()

    def generated(self, files):
        """What gen.py gives on a checkout with these files."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for top in ("platform", "tenants"):
                shutil.copytree(ROOT / top, root / top, ignore=shutil.ignore_patterns("__pycache__"))
            for p, text in files.items():
                (root / p).write_text(text)
            return changes.landing.page(root)

    def test_a_role_that_gives_people_a_tool_carries_the_regenerated_page(self):
        main = self.read(changes.PAGE)
        for files in (changes.role_change(self.read, self.paths, "get_salary_bands", "developer"),
                      changes.role_new_change(self.read, self.paths, "payroll-analyst", ["developer"], ["get_salary_bands"], [], [])):
            self.assertNotEqual(files[changes.PAGE], main)
            self.assertEqual(files[changes.PAGE], self.generated(files))

    def test_a_change_of_nobodys_access_leaves_the_page_alone(self):
        files = changes.role_change(self.read, self.paths, "searchConfluence", "jira-digest-agent")
        self.assertIn(changes.mcp.ROLES, files)
        self.assertNotIn(changes.PAGE, files)
        self.over[changes.PAGE] = "stale"  # not this change's to fix
        self.assertNotIn(changes.PAGE, changes.role_change(self.read, self.paths, "searchConfluence", "jira-digest-agent"))

    def test_a_page_the_portal_cant_generate_right_is_refused(self):
        give = lambda: changes.role_change(self.read, self.paths, "get_salary_bands", "developer")
        self.over[changes.PAGE] = "written by a newer generator"
        with self.assertRaisesRegex(changes.Refused, "isn't main's"):
            give()
        self.over = {"platform/experience/landing/sites.yaml": "sites: [{name: x}]"}
        with self.assertRaisesRegex(changes.Refused, r"can't be generated \(SiteError"):
            give()
        self.over = {}
        with mock.patch.object(changes.landing, "page", side_effect=OSError("disk full")), self.assertRaisesRegex(changes.Refused, "disk full"):
            give()


if __name__ == "__main__":
    unittest.main()
