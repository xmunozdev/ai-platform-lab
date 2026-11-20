#!/usr/bin/env bash
# web-search: AC2 a web_search call straight to the server (from a probe with the gateway proxy's
# label in platform) returns ≤ 5 results, each title + http(s) URL + snippet ≤ 300 chars, labelled
# untrusted (e2e: the SearXNG stand-in's 7 results, one long snippet, one javascript: URL);
# AC3 (e2e) probes whose own egress allows both can't connect to web-search or SearXNG: one with
# the proxy's label in agents, one without it in platform (controls: AC2 for web-search,
# web-search's own pod reaching SearXNG). web-search's lack of internet egress is the tools
# default-deny (infra/k3s); SearXNG's egress policy is open-webui's, checked there. The call
# through /mcp with a user's token, 401 without one and the trace: platform/rovo-mcp/smoke.sh.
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
  for ns in $P $A; do k -n "$ns" delete pod -l smoke=web-search --ignore-not-found --timeout=60s >/dev/null 2>&1; done
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

probe $P smoke-ws-gw "gateway.networking.k8s.io/gateway-name=lab-gateway"
probes=("$P/smoke-ws-gw")
if e2e; then
  probe $A smoke-ws-out "gateway.networking.k8s.io/gateway-name=lab-gateway,smoke-role=web-search-egress-control"
  probe $P smoke-ws-plain "smoke-role=web-search-egress-control"
  probes+=("$A/smoke-ws-out" "$P/smoke-ws-plain")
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
