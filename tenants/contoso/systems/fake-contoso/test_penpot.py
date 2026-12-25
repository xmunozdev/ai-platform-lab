"""Reads the generated .penpot packages back and compares them with their YAML source. Stdlib + PyYAML:

    python3 -m unittest discover -s tenants/contoso/systems/fake-contoso -p 'test_penpot.py'
"""

import json
import re
import unittest
import zipfile
from pathlib import Path

import yaml

import penpot_build as pb

ROOT = pb.ROOT


def package(src: Path) -> dict:
    with zipfile.ZipFile(src.with_suffix(".penpot")) as z:
        return {n: json.loads(z.read(n)) for n in z.namelist()}


def texts(node) -> list:
    if isinstance(node, dict):
        return ([node["text"]] if "text" in node else []) + [t for c in node.get("children", []) for t in texts(c)]
    return []


class Designs(unittest.TestCase):
    def setUp(self):
        self.srcs = pb.designs()
        self.assertTrue(self.srcs)

    def test_committed_package_is_not_stale(self):
        self.assertEqual(pb.main(["--check"]), 0)

    def test_manifest_names_the_file_and_every_entry_exists(self):
        for src in self.srcs:
            spec, pkg = yaml.safe_load(src.read_text(encoding="utf-8")), package(src)
            m = pkg["manifest.json"]
            self.assertEqual((m["type"], m["version"]), ("penpot/export-files", 1))
            [f] = m["files"]
            self.assertEqual(f["name"], spec["name"])
            self.assertEqual(pkg[f"files/{f['id']}.json"]["name"], spec["name"])

    def test_pages_frames_and_texts_match_the_yaml(self):
        for src in self.srcs:
            spec, pkg = yaml.safe_load(src.read_text(encoding="utf-8")), package(src)
            for page_spec in spec["pages"]:
                [page] = [v for k, v in pkg.items() if re.fullmatch(r"files/[^/]+/pages/[^/]+\.json", k)
                          and v["name"] == page_spec["name"]]
                shapes = {v["id"]: v for k, v in pkg.items() if k.startswith("files/")
                          and f"/pages/{page['id']}/" in k}
                frames = [s for s in shapes.values() if s["type"] == "frame" and s["id"] != ROOT
                          and s["parentId"] == ROOT and not s.get("mainInstance")]
                self.assertEqual({f["name"] for f in frames}, {f["name"] for f in page_spec["frames"]})
                for f_spec in page_spec["frames"]:
                    [frame] = [f for f in frames if f["name"] == f_spec["name"]]
                    self.assertEqual([shapes[c]["content"]["children"][0]["children"][0]["children"][0]["text"]
                                      for c in frame["shapes"]], [t["text"] for t in f_spec["texts"]])
                self.assertEqual(set(shapes[ROOT]["shapes"]), {s["id"] for s in shapes.values()
                                                               if s["parentId"] == ROOT and s["id"] != ROOT})

    def test_every_shape_points_at_a_parent_and_frame_that_exist(self):
        for src in self.srcs:
            pkg = package(src)
            by_page = {}
            for k, v in pkg.items():
                m = re.fullmatch(r"files/[^/]+/pages/([^/]+)/[^/]+\.json", k)
                if m:
                    by_page.setdefault(m.group(1), {})[v["id"]] = v
            for shapes in by_page.values():
                for s in shapes.values():
                    self.assertIn(s["parentId"], shapes)
                    self.assertIn(s["frameId"], shapes)
                    self.assertTrue(set(s.get("shapes", [])) <= set(shapes))

    def test_colors_typographies_and_components_match_the_yaml(self):
        for src in self.srcs:
            spec, pkg = yaml.safe_load(src.read_text(encoding="utf-8")), package(src)
            got = lambda kind, pkg=pkg: [v for k, v in pkg.items() if re.fullmatch(rf"files/[^/]+/{kind}/[^/]+\.json", k)]
            self.assertEqual({(c["name"], c["color"]) for c in got("colors")},
                             {(c["name"], c["color"]) for c in spec["tokens"]["colors"]})
            self.assertEqual({(t["name"], t["fontSize"], t["fontWeight"]) for t in got("typographies")},
                             {(t["name"], str(t["size"]), str(t["weight"])) for t in spec["tokens"]["typographies"]})
            self.assertEqual({c["name"] for c in got("components")}, {c["name"] for c in spec["components"]})
            for c in got("components"):  # the main instance exists and says which component it is
                [main] = [v for k, v in pkg.items() if k.endswith(f"/{c['mainInstanceId']}.json")]
                self.assertEqual((main["componentId"], main["mainInstance"]), (c["id"], True))

    def test_everything_is_fake(self):
        for src in self.srcs:
            blob = json.dumps(package(src))
            for email in re.findall(r"[\w.+-]+@([\w.-]+)", blob):
                self.assertEqual(email, "contoso-iberia.example")
            self.assertNotRegex(blob, r"https?://")


if __name__ == "__main__":
    unittest.main()
