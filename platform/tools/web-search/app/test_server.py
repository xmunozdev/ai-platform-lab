"""Unit tests run at image build (Dockerfile): web_search shaping and web_fetch rules, no network."""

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


def resolves(*addrs):
    return mock.patch.object(server.socket, "getaddrinfo",
                             return_value=[(2, 1, 6, "", (a, 0)) for a in addrs])


class Resp:
    def __init__(self, status, body=b"", ctype="text/html; charset=utf-8", location=None):
        import email.message
        self.status, self.body, self.headers = status, body, email.message.Message()
        self.headers["Content-Type"] = ctype
        self.location = location

    def getheader(self, name):
        return self.location if name == "Location" else None

    def read(self, n):
        out, self.body = self.body[:n], self.body[n:]
        return out

    def close(self):
        pass


PAGE = (b"<html><head><title>Fake page</title><script>steal()</script></head><body><nav>menu</nav>"
        b"<h1>Hello</h1><p>Public   text &amp; more.</p><style>p{}</style></body></html>")


class Fetch(unittest.TestCase):
    def call(self, url):
        return anyio.run(server.web_fetch, url)

    def test_refuses_schemes_ports_credentials(self):
        for url in ("file:///etc/passwd", "ftp://example.org/", "gopher://x/", "http://example.org:8080/",
                    "https://u:p@example.org/", "http:///nohost", "x" * 3000):
            with resolves("93.184.215.14"), self.assertRaisesRegex(server.ToolError, "^refused"):
                self.call(url)

    def test_refuses_private_addresses(self):
        for addr in ("169.254.169.254", "10.43.0.10", "127.0.0.1", "192.168.1.1", "172.18.0.2",
                     "100.64.0.1", "0.0.0.0", "::1", "fd00::1", "::ffff:10.0.0.1", "fe80::1"):
            with resolves(addr), self.assertRaisesRegex(server.ToolError, "not a public address"):
                self.call("http://contoso-hr.tools/")

    def test_refuses_if_any_address_is_private(self):
        with resolves("93.184.215.14", "10.0.0.1"), self.assertRaisesRegex(server.ToolError, "not a public"):
            self.call("https://example.org/")

    def test_reads_page_connecting_to_checked_address(self):
        with resolves("93.184.215.14"), mock.patch.object(server, "request", return_value=Resp(200, PAGE)) as r:
            out = self.call("https://example.org/a?b=1#frag")
        r.assert_called_once_with("https", "example.org", 443, "93.184.215.14", "/a?b=1")
        self.assertEqual(out["source"], "untrusted web content")
        self.assertEqual(out["title"], "Fake page")
        self.assertEqual(out["text"], "Hello\nPublic text & more.")
        self.assertFalse(out["truncated"])

    def test_caps_text(self):
        body = b"<p>" + b"word " * 5000 + b"</p>"
        with resolves("93.184.215.14"), mock.patch.object(server, "request", return_value=Resp(200, body)):
            out = self.call("http://example.org/")
        self.assertEqual(len(out["text"]), server.MAX_TEXT)
        self.assertTrue(out["truncated"])

    def test_redirect_to_private_is_refused(self):
        def addrs(host, *_a, **_k):
            return [(2, 1, 6, "", ("10.43.0.20" if host.startswith("contoso-hr") else "93.184.215.14", 0))]
        hop = Resp(302, location="http://contoso-hr.tools.svc.cluster.local/")
        with mock.patch.object(server.socket, "getaddrinfo", side_effect=addrs), \
                mock.patch.object(server, "request", return_value=hop) as r:
            with self.assertRaisesRegex(server.ToolError, "contoso-hr.tools.svc.cluster.local is not a public"):
                self.call("http://example.org/go")
        self.assertEqual(r.call_count, 1)

    def test_follows_public_redirect_and_limits_hops(self):
        with resolves("93.184.215.14"), mock.patch.object(
                server, "request", side_effect=[Resp(301, location="/b"), Resp(200, b"plain", "text/plain")]):
            out = self.call("http://example.org/a")
        self.assertEqual((out["url"], out["text"]), ("http://example.org/b", "plain"))
        with resolves("93.184.215.14"), mock.patch.object(
                server, "request", return_value=Resp(302, location="/loop")), \
                self.assertRaisesRegex(server.ToolError, "redirects"):
            self.call("http://example.org/a")

    def test_refuses_other_content_and_errors(self):
        with resolves("93.184.215.14"), mock.patch.object(
                server, "request", return_value=Resp(200, b"%PDF", "application/pdf")), \
                self.assertRaisesRegex(server.ToolError, "content type"):
            self.call("http://example.org/x.pdf")
        with resolves("93.184.215.14"), mock.patch.object(server, "request", side_effect=OSError("x")), \
                self.assertRaisesRegex(server.ToolError, "fetch failed: OSError"):
            self.call("http://example.org/")

    def test_allow_hosts_exempts_only_listed_host(self):
        with resolves("10.43.0.30"), mock.patch.object(server, "ALLOW_HOSTS", {"stand-in.tools"}), \
                mock.patch.object(server, "request", return_value=Resp(200, PAGE)):
            self.assertEqual(self.call("http://stand-in.tools/")["title"], "Fake page")
            with self.assertRaisesRegex(server.ToolError, "not a public"):
                self.call("http://other.tools/")


if __name__ == "__main__":
    unittest.main()
