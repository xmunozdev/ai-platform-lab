#!/usr/bin/env python3
"""web-search, called straight from a probe with the gateway proxy's label: web_search returns at
most 5 short results (title, http(s) URL, snippet <= 300 chars) labelled untrusted web content
(the SearXNG stand-in serves 7, one with a long snippet, one javascript: URL); pods whose own
egress allows them can't connect to web-search or SearXNG unless they are the proxy in platform.
web_fetch returns a page's readable text (the stand-in's, through a redirect) labelled untrusted;
it refuses the metadata IP and a redirect to a cluster Service, and the web-search pod can't open
a TCP connection to a private pod IP on :80, its own egress port. The call through /mcp with a user's token, without one, and its trace: platform/ai-gateway/mcp-gateway."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke, jload

T = "tools"
URL = f"http://web-search.{T}.svc.cluster.local:8080/mcp"
SX = f"http://searxng.{T}.svc.cluster.local:8080/healthz"
s = Smoke("platform/tools/web-search")
gw = s.probe("platform", "smoke-ws-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
out = s.probe("agents", "smoke-ws-out", {"gateway.networking.k8s.io/gateway-name": "lab-gateway",
                                         "smoke-role": "web-search-egress-control"}, image=s.CURL)
plain = s.probe("platform", "smoke-ws-plain", {"smoke-role": "web-search-egress-control"}, image=s.CURL)
# A private target on :80 that admits anyone (e2e/): only the caller's egress decides.
target = s.probe(T, "smoke-ws-target", {"smoke-role": "web-search-egress-target"}, cmd=("httpd", "-f", "-p", "80", "-h", "/tmp"),
                 pod_security={"sysctls": [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]})
s.ready(gw, out, plain, target)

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


def fetch(url, marker=""):
    """"ok <url>" for labelled page text (<= 8000 chars, no script) holding marker; the error text if refused."""
    body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "web_fetch", "arguments": {"url": url}}})
    code, text = s.curl(gw, URL, "-X", "POST", "-H", "content-type: application/json",
                        "-H", "accept: application/json, text/event-stream", "-d", body, timeout=60)
    try:
        r = json.loads(text)["result"]
        msg = r["content"][0]["text"]
        if r.get("isError"):
            return " ".join(msg.split())[:200]
        d = json.loads(msg)
        good = (d["source"] == "untrusted web content" and 0 < len(d["text"]) <= 8000 and marker in d["text"]
                and "SCRIPT-NOT-TEXT" not in d["text"])
        return f"ok {d['url']}" if good else f"bad shape: {d['url']} {' '.join(d['text'].split())[:80]}"
    except (KeyError, IndexError, TypeError, ValueError):
        return f"{code} {text[:200]}"


MOCK = f"http://searxng-mock.{T}.svc.cluster.local"
page = fetch(f"{MOCK}/hop", "FETCH-STAND-IN-7319")
fetched = s.check("web_fetch follows a redirect and returns the page's readable text (no script), labelled untrusted",
                  page == f"ok {MOCK}/page.html", page)
meta, cluster = fetch("http://169.254.169.254/latest/meta-data/"), fetch(f"{MOCK}/to-cluster")
s.denial("web_fetch refuses the metadata IP and a redirect to a cluster Service", control=fetched,
         blocked="169.254.169.254 is not a public address" in meta and f"searxng.{T}.svc.cluster.local is not a public address" in cluster,
         why=f"{meta!r} / {cluster!r}", control_why="web_fetch didn't return the stand-in page")
tip = s.k("-n", T, "get", "pod", target.split("/")[1], "-o", "jsonpath={.status.podIP}")[1]
ctl = bool(tip) and s.curl(plain, f"http://{tip}/", "-o", "/dev/null", timeout=5)[0] != 0
got = s.k("-n", T, "exec", "deploy/web-search", "--", "python3", "-c",
          "import socket, sys\ntry: socket.create_connection((sys.argv[1], 80), timeout=5).close(); print('open')\n"
          "except OSError: print('closed')", tip)[1]
s.denial("the web-search pod can't open a TCP connection to a private pod IP on :80", control=ctl,
         blocked="closed" in got.splitlines(), why=f"{got!r} to {tip}", control_why=f"the target {tip or '(no IP)'} didn't answer a probe allowed to reach it")
s.done()
