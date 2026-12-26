"""The canvas's check of a step's parameters, from the catalog.json the portal runs with."""
import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "app"), str(HERE.parents[2] / "platform/catalog")]
import changes  # noqa: E402


class CanvasCheck(unittest.TestCase):
    def test_a_step_says_which_parameter_is_missing_or_unknown(self):
        cat = json.loads((HERE / "manifests/catalog.json").read_text())
        tools = {t["name"]: t for s in cat["servers"] for t in s["tools"]}
        for target, text, want in (("searchJiraIssuesUsingJql", "", "needs jql"), ("web_search", "query=x\nday=1", "takes no day"),
                                   ("get_me", "", "only hosted agents may call get_me"), ("searchJiraIssuesUsingJql", "jql=x", "")):
            [error], _ = changes.step_errors("chat", [{"id": "x", "kind": "tool", "target": target, "text": text}], tools, set(), set())
            self.assertTrue(want in error and bool(error) == bool(want), (target, text, error))


if __name__ == "__main__":
    unittest.main()
