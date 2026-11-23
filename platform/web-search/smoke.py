#!/usr/bin/env python3
"""web-search, called straight from a probe with the gateway proxy's label: web_search returns at
most 5 short results (title, http(s) URL, snippet <= 300 chars) labelled untrusted web content
(the SearXNG stand-in serves 7, one with a long snippet, one javascript: URL); pods whose own
egress allows them can't connect to web-search or SearXNG unless they are the proxy in platform.
The call through /mcp with a user's token, without one, and its trace: platform/rovo-mcp."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Smoke, jload

T = "tools"
URL = f"http://web-search.{T}.svc.cluster.local:8080/mcp"
SX = f"http://searxng.{T}.svc.cluster.local:8080/healthz"
s = Smoke("platform/web-search")
gw = s.probe("platform", "smoke-ws-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
out = s.probe("agents", "smoke-ws-out", {"gateway.networking.k8s.io/gateway-name": "lab-gateway",
                                         "smoke-role": "web-search-egress-control"}, image=s.CURL)
plain = s.probe("platform", "smoke-ws-plain", {"smoke-role": "web-search-egress-control"}, image=s.CURL)
s.ready(gw, out, plain)

body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "web_search", "arguments": {"query": "kubernetes release"}}})
code, text = s.curl(gw, URL, "-X", "POST", "-H", "content-type: application/json", "-H", "accept: application/json, text/event-stream",
                    "-d", body, timeout=40)
try:
    d = json.loads(json.loads(text)["result"]["content"][0]["text"])
    rs = d["results"]
    shaped = all(set(r) == {"title", "url", "snippet"} and r["url"].startswith(("https://", "http://")) and r["title"]
                 and len(r["snippet"]) <= 300 for r in rs)
    good, why = d.get("source") == "untrusted web content" and len(rs) == 5 and shaped, f"{len(rs)} results, {d.get('source')!r}"
except (KeyError, IndexError, TypeError, ValueError):
    good, why = False, text[:200]
s.check("web_search returns 5 short results (title, http(s) URL, snippet <= 300) labelled untrusted web content",
        code == 200 and good, f"{code} {why}")
sx = s.k("-n", T, "exec", "deploy/web-search", "--", "python3", "-c",
         f"import urllib.request\nprint(urllib.request.urlopen('{SX}', timeout=5).status)")[1].endswith("200")
reached = [f"{p}:{u}" for p in (out, plain) for u in (URL, SX) if s.curl(p, u, "-o", "/dev/null", timeout=5)[0]]
s.denial("only the proxy in platform reaches web-search and SearXNG (not its label in agents, nor a plain pod)",
         control=good and sx, blocked=not reached, why=" ".join(reached), control_why="the call failed, or web-search can't reach SearXNG")
s.done()
