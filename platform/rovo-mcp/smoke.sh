#!/usr/bin/env bash
# Atlassian Rovo MCP behind lab-gateway at /mcp (ADR 0019). MCP clients get the
# upstream's tools; the gateway injects Secret atlassian-mcp and overrides the client's
# Authorization; MCP calls are traced, metadata only (ADR 0014). In e2e the Rovo stand-in
# (e2e/mock.js) answers 401 unless Authorization is the Secret's value. With LAB_ENV=vm, the
# tools/list checks call the real Rovo MCP (initialize + tools/list, twice per run).
# The gateway lists and allows only the read tools of manifests/tool-allowlist.yaml.
# The gateway sets every call's cloudId from ConfigMap lab-settings (ADR 0020);
# clients never send it. With LAB_ENV=vm, makes one real read (getJiraIssue ITS-1).
# Flux substitutes the site from ConfigMap flux-system/lab-settings; e2e also proves a
# Kustomization without it is not Ready, applies nothing and names it (throwaway smoke-rovo-nosite).
# /mcp is on listener http, so every gateway call carries Marta's token
# (platform/keycloak/contoso-token.sh); that token is the client Authorization checks.
# The MCP span carries the token's sub as enduser.pseudo.id, no username/email/name.
# Probe pods carry label smoke=rovo-mcp and are deleted on exit.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
# shellcheck source=platform/keycloak/contoso-token.sh
source ../keycloak/contoso-token.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
P=platform
O=observability
URL=http://lab-gateway.$P.svc/mcp
MOCK_URL=http://rovo-mcp-mock.$P.svc:8080/v2/mcp
CURL_IMAGE=curlimages/curl:8.22.0
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
TIMEOUT=10; [[ "${LAB_ENV:-}" == vm ]] && TIMEOUT=60
MOCK_TOOLS="createJiraIssue editJiraIssue getConfluenceContent getJiraCurrentUser getJiraIssue listConfluenceSpaces searchConfluence searchJiraIssuesUsingJql" # e2e/mock.js
WRITE_TOOLS="createJiraIssue editJiraIssue" # the stand-in's write tools, never allowed
ALLOW="$(./check-allowlist.sh --names 2>/dev/null | sort | tr '\n' ' ')"; ALLOW="${ALLOW% }"
CANARY="CANARY-ARG-4711"
ERR_CANARY="CANARY-ERR-4712"
CLIENT_AUTH='Basic Zm9vOmJhcg==' # foo:bar
FAKE_SITE="$(sed -n 's/.*cloudId: *\([0-9a-f-]*\).*/\1/p' e2e/lab-settings.yaml)" # fake e2e site id
FAKE_AUTH="$(sed -n 's/.*authorization: "Basic \(.*\)".*/\1/p' e2e/secrets.yaml)" # fake e2e credential
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=rovo-mcp --ignore-not-found --timeout=60s >/dev/null 2>&1
  ct_stop
  e2e && k -n tools delete kustomization smoke-rovo-nosite --ignore-not-found --timeout=60s >/dev/null 2>&1
  e2e && k -n tools delete configmap lab-settings --ignore-not-found >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# Probe pods, up for $SETTLE s before use: a fresh pod is open until the policy controller
# programs it.
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
start_probe() { # name labels
  k -n $P run "$1" --image="$CURL_IMAGE" --restart=Never --labels="smoke=rovo-mcp,$2" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"containers":[{"name":"c","image":"'"$CURL_IMAGE"'","command":["sleep","600"],'"$spec"'}]}}' >/dev/null 2>&1
}
probes=(smoke-mcp-client)
start_probe smoke-mcp-client "lab.ai/gateway-client=true"
if e2e; then start_probe smoke-mcp-direct "smoke-role=mcp-direct"; probes+=(smoke-mcp-direct); fi
for p in "${probes[@]}"; do k -n $P wait "pod/$p" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"
ct_start rovo-mcp || bad "smoke clients for Marta's tokens in realm contoso: couldn't create them"

# post <probe> <url> <session id> <JSON-RPC body> [curl args]: prints "<status> <session id>",
# then the JSON-RPC message (from a JSON body or the last SSE data: line), or "-". Never truncated:
# Rovo's tools/list is tens of KB, and a cut reply isn't JSON.
post() {
  local from=$1 url=$2 sid=$3 body=$4 hs=()
  shift 4
  [[ -n "$sid" && "$sid" != - ]] && hs=(-H "mcp-session-id: $sid")
  if [[ "$url" == "$URL" ]]; then ct_refresh; hs+=(-H "authorization: Bearer $CT_TOKEN"); fi
  k -n $P exec "$from" -- curl -sS -m "$TIMEOUT" -D - -H 'content-type: application/json' \
    -H 'accept: application/json, text/event-stream' "${hs[@]}" "$@" -d "$body" "$url" 2>&1 | python3 -c '
import sys
raw = sys.stdin.read().replace("\r", "")
head, _, body = raw.partition("\n\n")
while head.startswith("HTTP/") and body.startswith("HTTP/"):  # 100 Continue
    head, _, body = body.partition("\n\n")
lines = head.split("\n")
status = lines[0].split()[1] if lines[0].startswith("HTTP/") and len(lines[0].split()) > 1 else "000"
sid = next((l.split(":", 1)[1].strip() for l in lines[1:] if l.lower().startswith("mcp-session-id:")), "-")
data = [l[5:].strip() for l in body.split("\n") if l.startswith("data:")]
msg = (data[-1] if data else body.strip()) or "-"
print(status, sid); print(" ".join(msg.split()))'
}
INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"lab-smoke","version":"0"}}}'
NOTE='{"jsonrpc":"2.0","method":"notifications/initialized"}'
LIST='{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
call() { # tool jql (no cloudId: the gateway sets it)
  printf '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"%s","arguments":{"jql":"%s"}}}' "$1" "$2"
}
issue_call() { # issueIdOrKey [extra JSON members, e.g. '"cloudId":"x",']
  printf '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"getJiraIssue","arguments":{%s"issueIdOrKey":"%s"}}}' "${2:-}" "$1"
}
# session <probe> [curl args]: initialize + notifications/initialized through the gateway; sets
# SID (the gateway's session) and INIT_OUT.
session() {
  local from=$1; shift
  INIT_OUT="$(post "$from" "$URL" - "$INIT" "$@")"
  SID="$(head -1 <<<"$INIT_OUT" | cut -d' ' -f2)"
  post "$from" "$URL" "$SID" "$NOTE" "$@" >/dev/null
}
# The helpers below read the JSON on stdin: a big reply would exceed the 128 KiB argv limit.
names() { # JSON-RPC tools/list reply -> sorted tool names, space-separated
  printf '%s' "$1" | python3 -c 'import json, sys
try: print(" ".join(sorted(t["name"] for t in json.load(sys.stdin)["result"]["tools"])))
except Exception: print("")'
}
text() { # JSON-RPC tools/call reply -> result text, or "error: <message>"
  printf '%s' "$1" | python3 -c 'import json, sys
try:
    m = json.load(sys.stdin)
    print("error: " + m["error"]["message"] if "error" in m else " ".join(c.get("text", "") for c in m["result"]["content"]))
except Exception: print("")'
}
iserr() { # JSON-RPC tools/call reply -> "true"/"false" (result.isError), "" if there's no result
  printf '%s' "$1" | python3 -c 'import json, sys
try: print(str(bool(json.load(sys.stdin)["result"].get("isError", False))).lower())
except Exception: print("")'
}
hex() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }
C=smoke-mcp-client

# Initialize + tools/list through the gateway return the upstream's tools, unprefixed. e2e:
# every name is one of the stand-in's and both read tools are there (the allowlist hides the write ones).
session "$C"
init_line="$(head -1 <<<"$INIT_OUT")"
out="$(post "$C" "$URL" "$SID" "$LIST")"
got="$(names "$(tail -1 <<<"$out")")"
ac1=0
if [[ "$init_line" != 200* ]] || ! grep -q '"serverInfo"' <<<"$INIT_OUT"; then
  bad "initialize on $URL: '$(tr '\n' ' ' <<<"$INIT_OUT" | cut -c1-200)'"
elif e2e && [[ -n "$got" && " $got " == *" getJiraIssue "* && " $got " == *" searchJiraIssuesUsingJql "* ]] &&
  [[ -z "$(comm -23 <(tr ' ' '\n' <<<"$got") <(tr ' ' '\n' <<<"$MOCK_TOOLS"))" ]]; then ok "initialize + tools/list on /mcp return the stand-in's tools, unprefixed: $got"; ac1=1
elif ! e2e && [[ -n "$got" ]]; then ok "initialize + tools/list on /mcp return Rovo's tools ($(wc -w <<<"$got") tools)"; ac1=1
else bad "tools/list on /mcp returns the upstream's tools: got '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi

# (e2e): tools/call succeeds; the stand-in answers 401 unless it gets the Secret's value. The
# call carries a traceparent and the argument canary for the trace checks.
TID="$(hex 16)" SID_SPAN="$(hex 8)"
ac2=0
if e2e; then
  out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql "project = ITS AND text ~ $CANARY")" \
    -H "traceparent: 00-$TID-$SID_SPAN-01")"
  got="$(text "$(tail -1 <<<"$out")")"
  if [[ "$got" == "mock searchJiraIssuesUsingJql auth-ok" ]]; then ok "tools/call searchJiraIssuesUsingJql succeeds with the Secret's credential"; ac2=1
  else bad "tools/call searchJiraIssuesUsingJql succeeds: '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi
else echo "SKIP tools/call against the stand-in (e2e only; the VM checks Rovo's tools/list)"; fi

# A client-sent Authorization (Marta's token) doesn't reach upstream. e2e
# control: the stand-in itself rejects a foreign one (so a 200 through the gateway means the
# gateway replaced it). VM: weaker, no
# control (we don't call Rovo without the gateway): Rovo rejects foo:bar, so tools/list working
# with it shows the same; e2e is the real proof.
if e2e; then
  direct="$(post smoke-mcp-direct "$MOCK_URL" - "$INIT" -H "Authorization: $CLIENT_AUTH")"
  if [[ "$(head -1 <<<"$direct")" != 401* ]]; then
    echo "SKIP a client's Authorization doesn't reach upstream (control: the stand-in didn't reject it directly: $(head -1 <<<"$direct"))"
  else
    session "$C"
    out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql 'project = ITS')")"
    got="$(text "$(tail -1 <<<"$out")")"
    if [[ "$got" == "mock searchJiraIssuesUsingJql auth-ok" ]]; then ok "with the client's Bearer token the stand-in still sees the Secret's value (direct with another: 401)"
    else bad "a client's Authorization doesn't reach upstream: '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi
  fi
  # Clients can't bypass the gateway: the gateway client can't reach the upstream directly.
  # Control: the direct probe reached it above.
  if [[ "$(head -1 <<<"$direct")" != 401* ]]; then echo "SKIP gateway clients can't reach the upstream directly (control failed)"
  elif got="$(k -n $P exec "$C" -- curl -sS -m 5 -o /dev/null -w '%{http_code}' "$MOCK_URL" 2>&1)"; then
    bad "gateway clients can't reach the upstream directly: HTTP $got"
  else ok "gateway clients can't reach the upstream directly (NetworkPolicy)"; fi
else
  session "$C"
  out="$(post "$C" "$URL" "$SID" "$LIST")"
  got="$(names "$(tail -1 <<<"$out")")"
  if ((ac1 == 0)); then echo "SKIP a client's Authorization doesn't reach Rovo (control: failed)"
  elif [[ -n "$got" ]]; then ok "with the client's Bearer token Rovo still sees the Secret's value"
  else bad "a client's Authorization doesn't reach Rovo: $(tr '\n' ' ' <<<"$out" | cut -c1-200)"; fi
fi

# (VM): Rovo's tools/list through the gateway includes searchJiraIssuesUsingJql.
if e2e; then echo "SKIP Rovo's tools include searchJiraIssuesUsingJql (VM only)"
else
  session "$C"
  got="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
  if [[ " $got " == *" searchJiraIssuesUsingJql "* ]]; then ok "Rovo's tools/list through the gateway includes searchJiraIssuesUsingJql"
  else bad "Rovo's tools/list through the gateway includes searchJiraIssuesUsingJql: '$got'"; fi
fi

# (e2e): the Jaeger stand-in gets a span for the tools/call above, with the tool name; no attribute
# carries the argument canary, the result text or the credential (ADR 0014). An upstream error
# that echoes the arguments must not leak them either (mcp.error.message).
# jtrace <trace id>: the trace once it holds an MCP tool span (the proxy batches spans ~5 s).
jtrace() {
  local out="" i
  for ((i = 0; i < 20; i++)); do
    out="$(k get --raw "/api/v1/namespaces/$O/services/http:jaeger:16686/proxy/api/traces/$1" 2>/dev/null)"
    grep -q '"gen_ai.tool.name"' <<<"$out" && break
    sleep 3
  done
  printf '%s' "$out"
}
toolspan() { # trace JSON -> "<tool name> <mcp.method.name>" of the span with gen_ai.tool.name
  printf '%s' "$1" | python3 -c 'import json, sys
try: t = json.load(sys.stdin)["data"][0]
except Exception as e: print("none: no trace:", str(e)[:80]); sys.exit()
tags = lambda s: {x["key"]: x["value"] for x in s.get("tags", [])}
m = [tags(s) for s in t["spans"] if "gen_ai.tool.name" in tags(s)]
print(*(m[0].get(k, "-") for k in ("gen_ai.tool.name", "mcp.method.name"))) if m else print("none:", len(t["spans"]), "spans, none with gen_ai.tool.name")'
}
if ! e2e; then echo "SKIP MCP span in the trace stand-in (e2e only)"
elif ((ac2 == 0)); then echo "SKIP MCP span with the tool name, no arguments (control: failed)"
else
  trace="$(jtrace "$TID")"; span="$(toolspan "$trace")"
  if [[ "$span" == "searchJiraIssuesUsingJql tools/call" ]]; then
    ok "trace $TID has a span with gen_ai.tool.name=searchJiraIssuesUsingJql, mcp.method.name=tools/call"
    leaks=""
    for s in "$CANARY" auth-ok "$FAKE_AUTH" fake-token "$FAKE_SITE"; do grep -qF -- "$s" <<<"$trace" && leaks+=" '$s'"; done
    if [[ -z "$leaks" ]]; then ok "the trace holds neither the argument canary, the result text nor the credential"
    else bad "the trace contains:$leaks"; fi
  else bad "trace $TID has a span with gen_ai.tool.name=searchJiraIssuesUsingJql: '$span'"; fi
  # The MCP span says who called by the token's sub (a UUID) only; the token's username,
  # email and name are nowhere in the trace. Claims are read from Marta's token, never printed.
  ct_refresh
  claims="$(python3 -c 'import base64, json, sys
p = sys.argv[1].split(".")[1]; c = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
print(c.get("sub", "")); [print(c[k]) for k in ("preferred_username", "email", "name", "given_name", "family_name") if c.get(k)]' "$CT_TOKEN" 2>/dev/null)"
  sub="$(head -1 <<<"$claims")"
  who="$(printf '%s' "$trace" | python3 -c 'import json, sys
try: t = json.load(sys.stdin)["data"][0]
except Exception: print("none"); sys.exit()
tags = lambda s: {x["key"]: x["value"] for x in s.get("tags", [])}
print(*[tags(s).get("enduser.pseudo.id", "-") for s in t["spans"] if "gen_ai.tool.name" in tags(s)][:1] or ["none"])')"
  if [[ ! "$sub" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ || $(wc -l <<<"$claims") -lt 3 ]]; then
    bad "Marta's token has a UUID sub and a username/email to look for (control)"
  elif [[ "$who" == "$sub" ]]; then ok "the MCP span carries enduser.pseudo.id = the token's sub"
  else bad "the MCP span carries enduser.pseudo.id = the token's sub: got '$who'"; fi
  leaks=0
  while read -r v; do [[ -n "$v" ]] && grep -qiF -- "$v" <<<"$trace" && leaks=$((leaks + 1)); done < <(tail -n +2 <<<"$claims")
  if ((leaks == 0)); then ok "the trace holds none of the token's username, email or name ($(($(wc -l <<<"$claims") - 1)) values)"
  else bad "the trace holds $leaks of the token's username/email/name values"; fi
  # An upstream JSON-RPC error that echoes the arguments.
  TID2="$(hex 16)"
  out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql "FAIL $ERR_CANARY")" -H "traceparent: 00-$TID2-$(hex 8)-01")"
  got="$(text "$(tail -1 <<<"$out")")"
  trace="$(jtrace "$TID2")"
  if [[ "$got" != *"$ERR_CANARY"* || "$(toolspan "$trace")" != searchJiraIssuesUsingJql* ]]; then
    echo "SKIP an upstream error's text isn't in the trace (control: error '$got', span '$(toolspan "$trace")')"
  elif grep -qF -- "$ERR_CANARY" <<<"$trace"; then bad "an upstream error that echoes the arguments is in the trace"
  else ok "an upstream error that echoes the arguments isn't in the trace"; fi
fi

# The read-only allowlist (manifests/tool-allowlist.yaml, an MCP authorization policy on
# lab-mcp): tools/list is filtered to it and tools/call of any other tool is denied.
session "$C"
listed="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
# (e2e): tools/list returns exactly the allowlist; the stand-in's write tools are absent.
if ! e2e; then echo "SKIP tools/list equals the allowlist against the stand-in (e2e only; on the VM)"
elif [[ -z "$ALLOW" ]]; then bad "tools/list equals the allowlist: no allowlist (check-allowlist.sh --names)"
elif [[ "$listed" == "$ALLOW" ]]; then ok "tools/list returns exactly the allowlist ($(wc -w <<<"$ALLOW") tools), without $WRITE_TOOLS"
else bad "tools/list returns exactly the allowlist: got '$listed', want '$ALLOW'"; fi

# (e2e): tools/call of a write tool is denied by the gateway and never reaches the stand-in.
# The stand-in counts calls per tool since it started (GET /calls), so compare before and after.
# Control: an allowed call made in between is counted.
calls() { k -n $P exec smoke-mcp-direct -- curl -sS -m 5 "${MOCK_URL%/v2/mcp}/calls" 2>&1; }
count() { printf '%s' "$1" | python3 -c 'import json, sys
try: print(json.load(sys.stdin).get(sys.argv[1], 0))
except Exception: print("?")' "$2"; }
if ! e2e; then echo "SKIP a write tools/call is denied before upstream (e2e only: the VM never calls a write tool)"
else
  before="$(calls)"
  for tool in $WRITE_TOOLS; do
    out="$(post "$C" "$URL" "$SID" "$(call "$tool" 'project = ITS')")"
    got="$(text "$(tail -1 <<<"$out")")" code="$(head -1 <<<"$out" | cut -d' ' -f1)"
    if [[ "$got" != *auth-ok* ]] && { [[ "$got" == error:* ]] || ((code >= 400)); }; then
      ok "tools/call $tool is denied (HTTP $code, ${got:-no JSON-RPC result})"
    else bad "tools/call $tool is denied: HTTP $code '$got'"; fi
  done
  post "$C" "$URL" "$SID" "$(call getJiraIssue 'project = ITS')" >/dev/null # control
  after="$(calls)"
  delta() { echo $(($(count "$after" "$1") - $(count "$before" "$1"))); }
  if [[ "$before$after" == *'?'* || "$(count "$after" getJiraIssue)" == '?' ]] || (($(delta getJiraIssue) < 1)); then
    bad "the stand-in records no write call: its counter missed the allowed getJiraIssue call ('$before' -> '$after')"
  else
    rec=""; for tool in $WRITE_TOOLS; do (($(delta "$tool") == 0)) || rec+=" $tool"; done
    if [[ -z "$rec" ]]; then ok "the stand-in recorded no call of $WRITE_TOOLS (and recorded the allowed getJiraIssue)"
    else bad "the stand-in recorded calls of:$rec ('$before' -> '$after')"; fi
  fi
fi

# The allowlist is one manifest; the static check rejects any write-verb name. Negative
# control: the same manifest with createJiraIssue added fails the check.
tmp="$(mktemp)"
sed 's/"searchJiraIssuesUsingJql"/"searchJiraIssuesUsingJql", "createJiraIssue"/' manifests/tool-allowlist.yaml >"$tmp"
if ! out="$(./check-allowlist.sh 2>&1)"; then bad "the allowlist manifest passes the static check: $out"
elif ! grep -q createJiraIssue "$tmp"; then bad "static check (control: couldn't add a write tool to a copy)"
elif ./check-allowlist.sh "$tmp" >/dev/null 2>&1; then bad "the static check fails on a write tool: a copy with createJiraIssue passed"
else ok "the allowlist lives in manifests/tool-allowlist.yaml; the static check passes it and rejects a write tool"; fi
rm -f "$tmp"

# (VM): Rovo's tools/list through the gateway has no tool outside the allowlist.
if e2e; then echo "SKIP Rovo's tools/list stays inside the allowlist (VM only)"
elif [[ -z "$listed" ]]; then bad "Rovo's tools/list stays inside the allowlist: empty tools/list"
elif extra="$(comm -23 <(tr ' ' '\n' <<<"$listed") <(tr ' ' '\n' <<<"$ALLOW"))"; [[ -z "$extra" ]]; then
  ok "Rovo's tools/list through the gateway has only allowlisted tools: $listed"
else bad "Rovo's tools/list has tools outside the allowlist: $(tr '\n' ' ' <<<"$extra")"; fi

# The gateway binds every Rovo call to the site in ConfigMap lab-settings (ADR 0020).
# check-site.sh accepts the owner's site and fails clearly when the ConfigMap is
# missing (tools has none) or isn't a UUID.
F=flux-system
if ! out="$(./check-site.sh $F 2>&1)"; then bad "check-site.sh accepts the site: ConfigMap lab-settings in $F isn't accepted ($out)"
elif out="$(./check-site.sh tools 2>&1)"; then bad "check-site.sh fails when the ConfigMap is missing: passed in tools"
elif ! grep -q 'lab-settings' <<<"$out" || ! grep -q 'README' <<<"$out"; then bad "check-site.sh fails with a clear message: '$out'"
elif ./check-site.sh --value other-site || ./check-site.sh --value 00000000-0000-0000-0000-000000000000; then
  bad "check-site.sh rejects a value that isn't a site UUID: accepted 'other-site' or the nil UUID"
else ok "check-site.sh accepts the site in $F, fails clearly without the ConfigMap, rejects non-UUIDs and the nil UUID"; fi
site="$(k -n $F get configmap lab-settings -o jsonpath='{.data.cloudId}' 2>&1)"

# (e2e): without the ConfigMap the Kustomization is not Ready and names it. A throwaway
# copy of rovo-mcp in tools (no lab-settings there; Flux reads substituteFrom from the object's
# own namespace) must fail its build before applying anything. Control: rovo-mcp itself is Ready.
if ! e2e; then echo "SKIP a Kustomization without lab-settings is not Ready and names it (e2e only)"
else
  # The copy is the live rovo-mcp spec (postBuild included, so `optional: true` there would fail
  # this check), moved to tools; dependsOn dropped (those names are in flux-system).
  nosite() { # prints "<Ready status>|<message>|<inventory>" of the copy once it is not Ready
    local got="" i
    k -n $F get kustomization rovo-mcp -o json | python3 -c 'import json, sys
o = json.load(sys.stdin); s = o["spec"]; s.pop("dependsOn", None)
s["sourceRef"]["namespace"] = "flux-system"; s["targetNamespace"] = "tools"; s["prune"] = False
print(json.dumps({"apiVersion": o["apiVersion"], "kind": o["kind"],
  "metadata": {"name": "smoke-rovo-nosite", "namespace": "tools"}, "spec": s}))' |
      k apply -f - >/dev/null 2>&1
    for i in $(seq 1 60); do
      got="$(k -n tools get kustomization smoke-rovo-nosite -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}|{.status.conditions[?(@.type=="Ready")].message}' 2>&1)"
      [[ "$got" == False\|* ]] && break; sleep 2
    done
    echo "$got|$(k -n tools get kustomization smoke-rovo-nosite -o jsonpath='{.status.inventory.entries}' 2>&1)"
    k -n tools delete kustomization smoke-rovo-nosite --ignore-not-found --timeout=60s >/dev/null 2>&1
  }
  ready="$(k -n $F get kustomization rovo-mcp -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>&1)"
  if [[ "$ready" != True ]]; then bad "a Kustomization without lab-settings is not Ready: control failed, rovo-mcp is not Ready ($ready)"
  else
    got="$(nosite)"
    if [[ "$got" == False\|*lab-settings*\| ]]; then ok "without ConfigMap lab-settings the Kustomization is not Ready, applies nothing, and names it: $(cut -d'|' -f2 <<<"$got")"
    else bad "without ConfigMap lab-settings the Kustomization is not Ready and names it: '$got'"; fi
    # A lab-settings without key cloudId fails too (StrictPostBuildSubstitutions), never "".
    k -n tools create configmap lab-settings --from-literal=otherKey=x >/dev/null 2>&1
    got="$(nosite)"
    k -n tools delete configmap lab-settings --ignore-not-found >/dev/null 2>&1
    if [[ "$got" == False\|*cloudId*\| ]]; then ok "with lab-settings lacking key cloudId the Kustomization is not Ready, applies nothing, and names it: $(cut -d'|' -f2 <<<"$got")"
    else bad "with lab-settings lacking key cloudId the Kustomization is not Ready and names it: '$got'"; fi
  fi
fi

# (e2e): a call without cloudId and one with another site both reach the stand-in with the
# ConfigMap's value. Control: the stand-in recorded both calls at all.
if ! e2e; then echo "SKIP the stand-in receives the configured cloudId (e2e only; on the VM)"
else
  r="$(hex 4)"
  session "$C"
  post "$C" "$URL" "$SID" "$(issue_call "CID-$r-none")" >/dev/null
  post "$C" "$URL" "$SID" "$(issue_call "CID-$r-other" '"cloudId":"other-site",')" >/dev/null
  got="$(k -n $P exec smoke-mcp-direct -- curl -sS -m 5 "${MOCK_URL%/v2/mcp}/cloudids" 2>&1 | python3 -c 'import json, sys
try: m = json.load(sys.stdin); print(m.get(sys.argv[1], "-"), m.get(sys.argv[2], "-"))
except Exception: print("? ?")' "CID-$r-none" "CID-$r-other")"
  read -r none other <<<"$got"
  if [[ "$none" == [-?] || "$other" == [-?] ]]; then
    bad "the stand-in receives the configured cloudId: it didn't record the calls ('$got')"
  elif [[ "$got" == "$site $site" ]]; then ok "calls without cloudId and with cloudId 'other-site' both reach the stand-in with the configured site $site"
  else bad "the stand-in receives the configured cloudId: got '$got' (without, with 'other-site'), want '$site $site'"; fi
fi

# Schemas: tools/list through the gateway shows no cloudId parameter (the stand-in's and Rovo's
# schemas have it), so models never try to fill it in. Control: tools/list returned tools.
session "$C"
out="$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")"
got="$(printf '%s' "$out" | python3 -c 'import json, sys
try: t = json.load(sys.stdin)["result"]["tools"]
except Exception: print("?"); sys.exit()
has = lambda i: "cloudId" in (i.get("properties") or {}) or "cloudId" in (i.get("required") or [])
s = t and [x["name"] for x in t if has(x.get("inputSchema") or {})]
print("?" if not t else " ".join(s) or "none")')"
if [[ "$got" == "?" ]]; then bad "tools/list hides cloudId: no tools/list result (control)"
elif [[ "$got" == none ]]; then ok "tools/list through the gateway shows no cloudId parameter"
else bad "tools/list hides cloudId: still in $got"; fi

# (VM): one real read through the gateway, without cloudId. Catches a token without scopes,
# a wrong site or data that isn't loaded (the first was once found only by hand).
if e2e; then echo "SKIP real getJiraIssue ITS-1 through the gateway (VM only)"
else
  session "$C"
  reply="$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$(issue_call ITS-1)")")"
  got="$(text "$reply")"
  if [[ "$(iserr "$reply")" == false && "$got" == *"VPN drops every 10 minutes from home"* ]]; then
    ok "getJiraIssue ITS-1 without cloudId returns the fixture's summary through the gateway"
  else bad "getJiraIssue ITS-1 without cloudId returns the fixture: isError '$(iserr "$reply")', '$(cut -c1-200 <<<"$got")'"; fi
fi

# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/rovo-mcp || fail=1

exit $fail
