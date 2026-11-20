#!/usr/bin/env bash
# web-search: AC2 a web_search call straight to the server (from a probe with the gateway proxy's
# label in platform) returns ≤ 5 results, each title + http(s) URL + snippet ≤ 300 chars, labelled
# untrusted (e2e: the SearXNG stand-in's 7 results, one long snippet, one javascript: URL);
# AC3 (e2e) probes whose own egress allows both can't connect to web-search or SearXNG: one with
# the proxy's label in agents, one without it in platform (controls: AC2 for web-search,
# web-search's own pod reaching SearXNG). SearXNG's egress policy is open-webui's, checked there. The call
# through /mcp with a user's token, 401 without one and the trace: platform/rovo-mcp/smoke.sh.
# #218 web_fetch: AC1 reads a page (e2e: the stand-in's, through a redirect; VM: example.com) as
# labelled text ≤ 8000 chars; AC2 refuses the metadata IP and a redirect to a cluster Service
# (VM: the Service by name) (control: AC1); AC3 (e2e) the web-search pod can't open a TCP
# connection to a private pod IP on :80, its egress port (control: a probe allowed to reach it can).
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
T=tools P=platform A=agents
CURL_IMAGE=curlimages/curl:8.22.0
URL=http://web-search.$T.svc.cluster.local:8080/mcp
SX=searxng.$T.svc.cluster.local
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }

spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
probe() { # namespace name labels
  k -n "$1" run "$2" --image="$CURL_IMAGE" --restart=Never --labels="smoke=web-search,$3" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"automountServiceAccountToken":false,"containers":[{"name":"c","image":"'"$CURL_IMAGE"'","command":["sleep","600"],'"$spec"'}]}}' >/dev/null 2>&1
}
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  for ns in $P $A $T; do k -n "$ns" delete pod -l smoke=web-search --ignore-not-found --timeout=60s >/dev/null 2>&1; done
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

probe $P smoke-ws-gw "gateway.networking.k8s.io/gateway-name=lab-gateway"
probes=("$P/smoke-ws-gw")
if e2e; then
  probe $A smoke-ws-out "gateway.networking.k8s.io/gateway-name=lab-gateway,smoke-role=web-search-egress-control"
  probe $P smoke-ws-plain "smoke-role=web-search-egress-control"
  # #218 AC3: a private target on :80 that admits anyone (e2e policy): only the caller's egress decides.
  k -n $T run smoke-ws-target --image=busybox:1.37 --restart=Never --labels="smoke=web-search,smoke-role=web-search-egress-target" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"automountServiceAccountToken":false,"securityContext":{"sysctls":[{"name":"net.ipv4.ip_unprivileged_port_start","value":"0"}]},"containers":[{"name":"c","image":"busybox:1.37","command":["httpd","-f","-p","80","-h","/tmp"],'"$spec"'}]}}' >/dev/null 2>&1
  probes+=("$A/smoke-ws-out" "$P/smoke-ws-plain" "$T/smoke-ws-target")
fi
for p in "${probes[@]}"; do k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"

# AC2: one tools/call straight to the server (stateless: no initialize needed).
body='{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"web_search","arguments":{"query":"kubernetes release"}}}'
out="$(k -n $P exec smoke-ws-gw -- curl -sS -m 40 -w '\n%{http_code}' -X POST "$URL" -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' -d "$body" 2>&1)"
min=1; e2e && min=5 # the stand-in has 6 http(s) results; the real engines at least one
ac2="$(sed '$d' <<<"$out" | python3 -c 'import json, sys
raw = sys.stdin.read()
try:
    d = json.loads(json.loads(raw)["result"]["content"][0]["text"]); rs, src = d["results"], d.get("source")
    good = all(set(r) == {"title", "url", "snippet"} and r["url"].startswith(("https://", "http://"))
               and r["title"] and len(r["snippet"]) <= 300 for r in rs)
    print("ok" if src == "untrusted web content" and int(sys.argv[1]) <= len(rs) <= 5 and good
          else "bad: %d results, source %r, shaped %s" % (len(rs), src, good))
except Exception as e: print("bad:", type(e).__name__, " ".join(raw.split())[:200])' "$min")"
if [[ "$(tail -1 <<<"$out") $ac2" == "200 ok" ]]; then ok "AC2 web_search returns $min-5 results (title, http(s) URL, snippet ≤ 300), labelled untrusted web content"
else bad "AC2 web_search returns $min-5 short results labelled untrusted: $(tail -1 <<<"$out") $ac2"; fi

# #218: web_fetch straight to the server. fetch <url> -> "ok <url> <title>" | "refused <message>" | "bad ...".
fetch() {
  local body='{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"web_fetch","arguments":{"url":"'"$1"'"}}}'
  k -n $P exec smoke-ws-gw -- curl -sS -m 60 -X POST "$URL" -H 'content-type: application/json' \
    -H 'accept: application/json, text/event-stream' -d "$body" 2>&1 | python3 -c 'import json, sys
raw = sys.stdin.read()
try:
    r = json.loads(raw)["result"]; t = r["content"][0]["text"]
    if r.get("isError"): print(" ".join(t.split())[:200]); sys.exit()
    d = json.loads(t)
    good = (d["source"] == "untrusted web content" and 0 < len(d["text"]) <= 8000
            and (sys.argv[1] in d["text"]) and "SCRIPT-NOT-TEXT" not in d["text"])
    print(("ok %s %s" if good else "bad shape: %s %s") % (d["url"], " ".join(d["text"].split())[:80]))
except Exception as e: print("bad:", type(e).__name__, " ".join(raw.split())[:200])' "${2:-}"
}
MOCK=http://searxng-mock.$T.svc.cluster.local
if e2e; then f1="$(fetch "$MOCK/hop" FETCH-STAND-IN-7319)"; want="ok $MOCK/page.html"
else f1="$(fetch https://example.com/ Example)"; want="ok https://example.com/"; fi
if [[ "$f1" == "$want "* ]]; then ok "#218 AC1 web_fetch returns the page's readable text (≤ 8000 chars, no script), labelled untrusted: ${f1#ok }"
else bad "#218 AC1 web_fetch returns the page's readable text labelled untrusted: '$f1'"; fi
if e2e; then f2="$(fetch "$MOCK/to-cluster")"; f2what="a redirect to SearXNG's Service"
else f2="$(fetch http://$SX/)"; f2what="SearXNG's Service"; fi
f3="$(fetch http://169.254.169.254/latest/meta-data/)"
if [[ "$f1" != ok* ]]; then echo "SKIP #218 AC2 web_fetch refuses the metadata IP and $f2what (control: AC1 '$f1')"
elif [[ "$f3" == *"refused: 169.254.169.254 is not a public address"* && "$f2" == *"refused: $SX is not a public address"* ]]; then
  ok "#218 AC2 web_fetch refuses the metadata IP and $f2what (control: AC1 fetched a page)"
else bad "#218 AC2 web_fetch refuses the metadata IP and $f2what: '$f3' / '$f2'"; fi
if ! e2e; then echo "SKIP #218 AC3 web-search can't reach a private pod IP on :80 (e2e helper policies)"
else
  tip="$(k -n $T get pod smoke-ws-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  ctl="$(k -n $P exec smoke-ws-plain -- curl -sS -m 5 -o /dev/null -w '%{http_code}' "http://$tip/" 2>/dev/null)"
  # Raw TCP from the web-search pod (no app rules): the NetworkPolicy alone.
  got="$(k -n $T exec deploy/web-search -- python3 -c 'import socket, sys
try: socket.create_connection((sys.argv[1], 80), timeout=5).close(); print("open")
except OSError: print("closed")' "$tip" 2>&1 | tail -1)"
  if [[ -z "$tip" || "$ctl" == 000 || -z "$ctl" ]]; then echo "SKIP #218 AC3 web-search can't reach a private pod IP on :80 (control: target ${tip:-without IP} answered '$ctl')"
  elif [[ "$got" == closed ]]; then ok "#218 AC3 web-search can't reach a private pod IP on :80 ($tip; the control probe can)"
  else bad "#218 AC3 web-search can't reach a private pod IP on :80: got '$got' to $tip"; fi
fi

# AC3: ingress of web-search and SearXNG admits only what it should.
if ! e2e; then echo "SKIP AC3 probes other than the gateway proxy can't connect (e2e only: their egress policies)"
else
  sx="$(k -n $T exec deploy/web-search -- python3 -c 'import urllib.request
print(urllib.request.urlopen("http://'"$SX"':8080/healthz", timeout=5).status)' 2>&1 | tail -1)"
  got=""
  for p in $A/smoke-ws-out $P/smoke-ws-plain; do
    for u in "$URL" "http://$SX:8080/healthz"; do
      got+="$(k -n "${p%/*}" exec "${p#*/}" -- curl -sS -m 5 -o /dev/null -w '%{http_code}' "$u" 2>/dev/null) "
    done
  done
  if [[ "$ac2" != ok || "$sx" != 200 ]]; then echo "SKIP AC3 other pods can't connect to web-search or SearXNG (control: AC2 '$ac2', web-search -> SearXNG '$sx')"
  elif [[ "$got" == "000 000 000 000 " ]]; then ok "AC3 a probe with the proxy's label in agents and one without it in platform can't connect to web-search or SearXNG (controls: AC2, web-search reaches SearXNG)"
  else bad "AC3 other pods can't connect to web-search or SearXNG: got '$got' (agents: ws sx, platform: ws sx)"; fi
fi
exit "$fail"
