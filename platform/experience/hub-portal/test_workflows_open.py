"""Every workflow in Git opens on the canvas, and saving it as opened changes nothing."""
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "app"))
import changes  # noqa: E402
import flow_file  # noqa: E402


class Workflows(unittest.TestCase):
    def test_each_opens_and_saves_as_it_was(self):
        paths = {str(p.relative_to(ROOT)) for d in ("tenants", "platform", "clients", "docs") for p in (ROOT / d).rglob("*") if p.is_file()}
        read = lambda p: (ROOT / p).read_text()
        flows = sorted(p for p in paths if changes.matches(p, changes.workflow_path("*")))
        self.assertTrue(flows)
        for p in flows:
            w = changes.mcp.read_yaml(read(p))
            rows = json.loads(json.dumps([flow_file.row(st) for st in w["steps"]]))
            save = lambda rows, p=p, w=w: changes.workflow_edit(read, paths, pathlib.Path(p).stem, changes.version(read(p)), rows, w["maxSteps"])
            with self.assertRaisesRegex(changes.Refused, "nothing changed", msg=p):
                save(rows)
            new = save([{**rows[0], "id": "renamed"}, *rows[1:]])[p] if len(rows) == 1 else None
            if new:
                self.assertEqual(new, read(p).replace(f"- id: {rows[0]['id']}", "- id: renamed"), p)


if __name__ == "__main__":
    unittest.main()
