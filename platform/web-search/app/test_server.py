"""Unit tests run at image build (Dockerfile): result shaping (#217 AC2) without a cluster."""

import unittest
from unittest import mock

import anyio

import server

RAW = {"results": [{"title": f"T{i}", "url": f"https://example.org/{i}", "content": "x" * 400} for i in range(7)]
       + [{"title": "bad", "url": "javascript:alert(1)", "content": "y"},
          {"title": "long", "url": "https://example.org/" + "a" * 500, "content": "z"}]}


class Shape(unittest.TestCase):
    def test_at_most_five_short_labelled(self):
        out = server.shape(RAW)
        self.assertEqual(out["source"], "untrusted web content")
        self.assertEqual(len(out["results"]), 5)
        for r in out["results"]:
            self.assertEqual(set(r), {"title", "url", "snippet"})
            self.assertLessEqual(len(r["snippet"]), 300)

    def test_drops_non_http_and_long_urls(self):
        out = server.shape({"results": RAW["results"][-2:] + [RAW["results"][0]]})
        self.assertEqual([r["url"] for r in out["results"]], ["https://example.org/0"])

    def test_empty(self):
        self.assertEqual(server.shape({})["results"], [])


class Tool(unittest.TestCase):
    def call(self, q):
        return anyio.run(server.web_search, q)

    def test_calls_searxng(self):
        with mock.patch.object(server, "search", return_value=RAW) as s:
            self.assertEqual(len(self.call("  kubernetes   news ")["results"]), 5)
        s.assert_called_once_with("kubernetes news")

    def test_rejects_bad_query(self):
        for q in ("", "   ", "q" * 201):
            with self.assertRaises(server.ToolError):
                self.call(q)

    def test_search_error_is_a_tool_error(self):
        with mock.patch.object(server, "search", side_effect=OSError("down")):
            with self.assertRaisesRegex(server.ToolError, "search failed: OSError"):
                self.call("x")


if __name__ == "__main__":
    unittest.main()
