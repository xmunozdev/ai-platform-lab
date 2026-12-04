#!/usr/bin/env python3
"""web-search, called straight from a probe with the gateway proxy's label: web_search returns at
most 5 short results (title, http(s) URL, snippet <= 300 chars) labelled untrusted web content
(the SearXNG stand-in serves 7, one with a long snippet, one javascript: URL); pods whose own
egress allows them can't connect to web-search or SearXNG unless they are the proxy in platform.
web_fetch reads a page through a redirect as labelled text <= 8000 chars without script, refuses
the metadata IP and a redirect to a cluster Service (control: the page), and the web-search pod
can't open TCP to a private pod IP on :80, its public egress port (control: a probe allowed to).
The call through /mcp with a user's token, without one, and its trace: platform/rovo-mcp."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Smoke, jload

T = "tools"
URL = f"http://web-search.{T}.svc.cluster.local:8080/mcp"
SX_HOST = f"searxng.{T}.svc.cluster.local"
SX = f"http://{SX_HOST}:8080/healthz"
MOCK = f"http://searxng-mock.{T}.svc.cluster.local"
s = Smoke("platform/web-search")
gw = s.probe("platform", "smoke-ws-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
out = s.probe("agents", "smoke-ws-out", {"gateway.networking.k8s.io/gateway-name": "lab-gateway",
                                         "smoke-role": "web-search-egress-control"}, image=s.CURL)
plain = s.probe("platform", "smoke-ws-plain", {"smoke-role": "web-search-egress-control"}, image=s.CURL)
# A private target on :80 that admits anyone (e2e policy): only the caller's egress decides.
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
    """web_fetch straight to the server: "ok <url> <text>" | the refusal | "bad ..."."""
    body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "web_fetch", "arguments": {"url": url}}})
    code, text = s.curl(gw, URL, "-X", "POST", "-H", "content-type: application/json", "-H", "accept: application/json, text/event-stream",
                        "-d", body, timeout=60)
    try:
        r = json.loads(text)["result"]
        t = r["content"][0]["text"]
        if r.get("isError"):
            return " ".join(t.split())[:200]
        d = json.loads(t)
        good = (d["source"] == "untrusted web content" and 0 < len(d["text"]) <= 8000
                and marker in d["text"] and "SCRIPT-NOT-TEXT" not in d["text"])
        return ("ok %s %s" if good else "bad shape: %s %s") % (d["url"], " ".join(d["text"].split())[:80])
    except (KeyError, IndexError, TypeError, ValueError):
        return f"bad: {code} {' '.join(text.split())[:200]}"


f1 = fetch(f"{MOCK}/hop", "FETCH-STAND-IN-7319")
page = s.check("web_fetch follows a redirect to the page and returns its readable text (<= 8000 chars, no script), labelled untrusted",
               f1.startswith(f"ok {MOCK}/page.html "), f1)
f2, f3 = fetch(f"{MOCK}/to-cluster"), fetch("http://169.254.169.254/latest/meta-data/")
s.denial("web_fetch refuses the metadata IP and a redirect to SearXNG's Service", control=page,
         blocked="refused: 169.254.169.254 is not a public address" in f3 and f"refused: {SX_HOST} is not a public address" in f2,
         why=f"{f3!r} / {f2!r}", control_why="web_fetch didn't return the page")
tip = s.out("-n", T, "get", "pod", "smoke-ws-target", "-o", "jsonpath={.status.podIP}")
ctl = bool(tip) and s.curl(plain, f"http://{tip}/", "-o", "/dev/null", timeout=5)[0] != 0
# Raw TCP from the web-search pod (no app rules): the NetworkPolicy alone.
got = s.k("-n", T, "exec", "deploy/web-search", "--", "python3", "-c",
          "import socket, sys\ntry: socket.create_connection((sys.argv[1], 80), timeout=5).close(); print('open')\n"
          "except OSError: print('closed')", tip or "0.0.0.0")[1].splitlines()[-1:]
s.denial(f"web-search can't open TCP to a private pod IP on :80 ({tip})", control=ctl, blocked=got == ["closed"],
         why=str(got), control_why=f"the plain probe couldn't reach the target {tip or '(no IP)'}")
s.done()
