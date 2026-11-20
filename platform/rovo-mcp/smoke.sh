#!/usr/bin/env bash
# #114 AC1-AC6: Atlassian Rovo MCP behind lab-gateway at /mcp (ADR 0019). MCP clients get the
# upstream's tools; the gateway injects Secret atlassian-mcp and overrides the client's
# Authorization; MCP calls are traced, metadata only (ADR 0014). In e2e the Rovo stand-in
# (e2e/mock.js) answers 401 unless Authorization is the Secret's value. With LAB_ENV=vm, AC1,
# AC3 and AC5 call the real Rovo MCP (initialize + tools/list, twice per run).
# #115 AC1-AC4: the gateway lists and allows only the read tools of manifests/tool-allowlist.yaml.
# #129 AC1-AC3: the gateway sets every call's cloudId from ConfigMap lab-settings (ADR 0020);
# clients never send it. With LAB_ENV=vm, AC3 makes one real read (getJiraIssue ITS-1).
# #139 AC2/AC3/AC5: Flux applies it, health-checks it and substitutes the site from ConfigMap
# flux-system/lab-settings; the preflights are smoke checks. e2e also proves a Kustomization
# without the ConfigMap is not Ready and names it (throwaway smoke-rovo-nosite in tools).
# #22: /mcp is on listener http, so every gateway call carries Marta's token
# (platform/keycloak/contoso-token.sh); that token is the client Authorization AC3 checks.
# #183 AC1-AC2: the MCP span carries the token's sub as enduser.pseudo.id, no username/email/name.
# #24 AC1-AC3: /mcp federates contoso-hr too; its calls carry a token exchanged for aud contoso-hr
# (the server rejects Marta's gateway token: checked directly, control the call through /mcp);
# with contoso-hr scaled to 0 (e2e) Rovo still lists and answers.
# #217: web_search (platform/web-search) through /mcp: results and a span with the user's
# pseudonymous id with a token, 401 without one.
# #27 AC1-AC2: Ana's hr role removed (admin API, restored on exit): her refreshed token loses
# get_salary_bands; her token minted before keeps it until it expires.
# Probe pods carry label smoke=rovo-mcp and are deleted on exit.
set -uo pipefail
export LC_ALL=C # sort/comm order = Python's (names() below)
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
HR_TOOLS="get_my_absences get_salary_bands get_team_absences" # platform/contoso-hr, the second target
WS_TOOLS="web_fetch web_search" # platform/web-search (catalog auth: none)
HR_URL=http://contoso-hr.tools.svc.cluster.local:8080/mcp
WRITE_TOOLS="createJiraIssue editJiraIssue" # the stand-in's write tools, never allowed (#115)
ALLOW="$(./check-allowlist.sh --names 2>/dev/null | sort | tr '\n' ' ')"; ALLOW="${ALLOW% }"
ROLE_TOOLS="get_salary_bands get_team_absences" # #25: not for employee alone (Marta)
MARTA_ALLOW="$(tr ' ' '\n' <<<"$ALLOW" | grep -vxF -f <(tr ' ' '\n' <<<"$ROLE_TOOLS") | tr '\n' ' ')"; MARTA_ALLOW="${MARTA_ALLOW% }"
CANARY="CANARY-ARG-4711"
ERR_CANARY="CANARY-ERR-4712"
CLIENT_AUTH='Basic Zm9vOmJhcg==' # foo:bar
FAKE_SITE="$(sed -n 's/.*cloudId: *\([0-9a-f-]*\).*/\1/p' e2e/lab-settings.yaml)" # fake e2e site id
FAKE_AUTH="$(sed -n 's/.*authorization: "Basic \(.*\)".*/\1/p' e2e/secrets.yaml)" # fake e2e credential
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=rovo-mcp --ignore-not-found --timeout=60s >/dev/null 2>&1
  e2e && k -n tools scale deployment/contoso-hr --replicas=1 >/dev/null 2>&1 # #24 AC3
  [[ -n "${HR_REVOKED:-}" ]] && ct_role add ana hr # #27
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
ct_start rovo-mcp || bad "#22 smoke clients for Marta's tokens in realm contoso: couldn't create them"

# post <probe> <url> <session id> <JSON-RPC body> [curl args]: prints "<status> <session id>",
# (gateway calls carry Marta's token, or $BEARER when set)
# then the JSON-RPC message (from a JSON body or the last SSE data: line), or "-". Never truncated:
# Rovo's tools/list is tens of KB, and a cut reply isn't JSON (#114 VM deploy).
post() {
  local from=$1 url=$2 sid=$3 body=$4 hs=()
  shift 4
  [[ -n "$sid" && "$sid" != - ]] && hs=(-H "mcp-session-id: $sid")
  if [[ "$url" == "$URL" && -n "${BEARER:-}" ]]; then hs+=(-H "authorization: Bearer $BEARER")
  elif [[ "$url" == "$URL" ]]; then ct_refresh; hs+=(-H "authorization: Bearer $CT_TOKEN"); fi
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
call() { # tool jql (no cloudId: the gateway sets it, #129)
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

# AC1: initialize + tools/list through the gateway return the upstream's tools, unprefixed. e2e:
# every name is one of the stand-in's and both read tools are there (#115 hides the write ones).
session "$C"
init_line="$(head -1 <<<"$INIT_OUT")"
out="$(post "$C" "$URL" "$SID" "$LIST")"
got="$(names "$(tail -1 <<<"$out")")"
ac1=0
if [[ "$init_line" != 200* ]] || ! grep -q '"serverInfo"' <<<"$INIT_OUT"; then
  bad "#114 AC1 initialize on $URL: '$(tr '\n' ' ' <<<"$INIT_OUT" | cut -c1-200)'"
elif e2e && [[ -n "$got" && " $got " == *" getJiraIssue "* && " $got " == *" searchJiraIssuesUsingJql "* ]] &&
  [[ -z "$(comm -23 <(tr ' ' '\n' <<<"$got") <(tr ' ' '\n' <<<"$MOCK_TOOLS $HR_TOOLS $WS_TOOLS" | sort))" ]]; then ok "#114 AC1 initialize + tools/list on /mcp return the stand-in's (and contoso-hr's, web-search's) tools, unprefixed: $got"; ac1=1
elif ! e2e && [[ -n "$got" ]]; then ok "#114 AC1 initialize + tools/list on /mcp return Rovo's tools ($(wc -w <<<"$got") tools)"; ac1=1
else bad "#114 AC1 tools/list on /mcp returns the upstream's tools: got '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi

# AC2 (e2e): tools/call succeeds; the stand-in answers 401 unless it gets the Secret's value. The
# call carries a traceparent and the argument canary for AC6.
TID="$(hex 16)" SID_SPAN="$(hex 8)"
ac2=0
if e2e; then
  out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql "project = ITS AND text ~ $CANARY")" \
    -H "traceparent: 00-$TID-$SID_SPAN-01")"
  got="$(text "$(tail -1 <<<"$out")")"
  if [[ "$got" == "mock searchJiraIssuesUsingJql auth-ok" ]]; then ok "#114 AC2 tools/call searchJiraIssuesUsingJql succeeds with the Secret's credential"; ac2=1
  else bad "#114 AC2 tools/call searchJiraIssuesUsingJql succeeds: '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi
else echo "SKIP #114 AC2 tools/call against the stand-in (e2e only; AC5 checks Rovo on the VM)"; fi

# AC3: a client-sent Authorization (since #22, Marta's token) doesn't reach upstream. e2e
# control: the stand-in itself rejects a foreign one (so a 200 through the gateway means the
# gateway replaced it). VM: weaker, no
# control (we don't call Rovo without the gateway): Rovo rejects foo:bar, so tools/list working
# with it shows the same; e2e is the real proof.
if e2e; then
  direct="$(post smoke-mcp-direct "$MOCK_URL" - "$INIT" -H "Authorization: $CLIENT_AUTH")"
  if [[ "$(head -1 <<<"$direct")" != 401* ]]; then
    echo "SKIP #114 AC3 a client's Authorization doesn't reach upstream (control: the stand-in didn't reject it directly: $(head -1 <<<"$direct"))"
  else
    session "$C"
    out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql 'project = ITS')")"
    got="$(text "$(tail -1 <<<"$out")")"
    if [[ "$got" == "mock searchJiraIssuesUsingJql auth-ok" ]]; then ok "#114 AC3 with the client's Bearer token the stand-in still sees the Secret's value (direct with another: 401)"
    else bad "#114 AC3 a client's Authorization doesn't reach upstream: '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi
  fi
  # Clients can't bypass the gateway: the gateway client can't reach the upstream directly.
  # Control: the direct probe reached it above.
  if [[ "$(head -1 <<<"$direct")" != 401* ]]; then echo "SKIP #114 AC3 gateway clients can't reach the upstream directly (control failed)"
  elif got="$(k -n $P exec "$C" -- curl -sS -m 5 -o /dev/null -w '%{http_code}' "$MOCK_URL" 2>&1)"; then
    bad "#114 AC3 gateway clients can't reach the upstream directly: HTTP $got"
  else ok "#114 AC3 gateway clients can't reach the upstream directly (NetworkPolicy)"; fi
else
  session "$C"
  out="$(post "$C" "$URL" "$SID" "$LIST")"
  got="$(names "$(tail -1 <<<"$out")")"
  if ((ac1 == 0)); then echo "SKIP #114 AC3 a client's Authorization doesn't reach Rovo (control: AC1 failed)"
  elif [[ -n "$got" ]]; then ok "#114 AC3 with the client's Bearer token Rovo still sees the Secret's value"
  else bad "#114 AC3 a client's Authorization doesn't reach Rovo: $(tr '\n' ' ' <<<"$out" | cut -c1-200)"; fi
fi

# AC4: check-secret.sh reports a missing Secret atlassian-mcp with a pointer to #111.
if ! secrets_readable $P; then echo "SKIP #114 AC4, #139 AC5 the owner's Secrets and check-secret*.sh ($SMOKE_NO_SECRETS)"
else
  if ! out="$(./check-secret.sh $P 2>&1)"; then bad "#114 AC4 check-secret.sh fails when the Secret is missing: control failed, the Secret in $P isn't seen ($out)"
  elif out="$(./check-secret.sh tools 2>&1)"; then bad "#114 AC4 check-secret.sh fails when the Secret is missing: passed in tools"
  elif grep -q 'atlassian-mcp' <<<"$out" && grep -q '#111' <<<"$out"; then ok "#114 AC4 check-secret.sh fails with a clear message when the Secret is missing"
  else bad "#114 AC4 check-secret.sh fails with a clear message when the Secret is missing: '$out'"; fi
  # #139 AC5: Flux applies the backend whatever the Secret; the preflight is now this smoke check,
  # with check-secret.sh's own message.
  if out="$(./check-secret.sh $P 2>&1)"; then ok "#139 AC5 Secret atlassian-mcp is present in $P ($out)"
  else bad "#139 AC5 Secret atlassian-mcp is present in $P: $out"; fi
fi

# AC5 (VM): Rovo's tools/list through the gateway includes searchJiraIssuesUsingJql.
if e2e; then echo "SKIP #114 AC5 Rovo's tools include searchJiraIssuesUsingJql (VM only)"
else
  session "$C"
  got="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
  if [[ " $got " == *" searchJiraIssuesUsingJql "* ]]; then ok "#114 AC5 Rovo's tools/list through the gateway includes searchJiraIssuesUsingJql"
  else bad "#114 AC5 Rovo's tools/list through the gateway includes searchJiraIssuesUsingJql: '$got'"; fi
fi

# AC6 (e2e): the Jaeger stand-in gets a span for AC2's call with the tool name; no attribute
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
if ! e2e; then echo "SKIP #114 AC6 MCP span in the trace stand-in (e2e only)"
elif ((ac2 == 0)); then echo "SKIP #114 AC6 MCP span with the tool name, no arguments (control: AC2 failed)"
else
  trace="$(jtrace "$TID")"; span="$(toolspan "$trace")"
  if [[ "$span" == "searchJiraIssuesUsingJql tools/call" ]]; then
    ok "#114 AC6 trace $TID has a span with gen_ai.tool.name=searchJiraIssuesUsingJql, mcp.method.name=tools/call"
    leaks=""
    for s in "$CANARY" auth-ok "$FAKE_AUTH" fake-token "$FAKE_SITE"; do grep -qF -- "$s" <<<"$trace" && leaks+=" '$s'"; done
    if [[ -z "$leaks" ]]; then ok "#114 AC6 the trace holds neither the argument canary, the result text nor the credential"
    else bad "#114 AC6 the trace contains:$leaks"; fi
  else bad "#114 AC6 trace $TID has a span with gen_ai.tool.name=searchJiraIssuesUsingJql: '$span'"; fi
  # #183: the MCP span says who called by the token's sub (a UUID) only; the token's username,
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
    bad "#183 AC1 Marta's token has a UUID sub and a username/email to look for (control)"
  elif [[ "$who" == "$sub" ]]; then ok "#183 AC1 the MCP span carries enduser.pseudo.id = the token's sub"
  else bad "#183 AC1 the MCP span carries enduser.pseudo.id = the token's sub: got '$who'"; fi
  leaks=0
  while read -r v; do [[ -n "$v" ]] && grep -qiF -- "$v" <<<"$trace" && leaks=$((leaks + 1)); done < <(tail -n +2 <<<"$claims")
  if ((leaks == 0)); then ok "#183 AC2 the trace holds none of the token's username, email or name ($(($(wc -l <<<"$claims") - 1)) values)"
  else bad "#183 AC2 the trace holds $leaks of the token's username/email/name values"; fi
  # An upstream JSON-RPC error that echoes the arguments.
  TID2="$(hex 16)"
  out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql "FAIL $ERR_CANARY")" -H "traceparent: 00-$TID2-$(hex 8)-01")"
  got="$(text "$(tail -1 <<<"$out")")"
  trace="$(jtrace "$TID2")"
  if [[ "$got" != *"$ERR_CANARY"* || "$(toolspan "$trace")" != searchJiraIssuesUsingJql* ]]; then
    echo "SKIP #114 AC6 an upstream error's text isn't in the trace (control: error '$got', span '$(toolspan "$trace")')"
  elif grep -qF -- "$ERR_CANARY" <<<"$trace"; then bad "#114 AC6 an upstream error that echoes the arguments is in the trace"
  else ok "#114 AC6 an upstream error that echoes the arguments isn't in the trace"; fi
fi

# #115: the read-only allowlist (manifests/tool-allowlist.yaml, an MCP authorization policy on
# lab-mcp): tools/list is filtered to it and tools/call of any other tool is denied.
session "$C"
listed="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
# AC1 (e2e) / #25 AC1: Marta's (employee) tools/list is exactly the allowlist minus the tools for
# other roles; the stand-in's write tools are absent.
if ! e2e; then echo "SKIP #115 AC1 #25 AC1 Marta's tools/list equals her allowlist against the stand-in (e2e only; AC4 on the VM)"
elif [[ -z "$ALLOW" ]]; then bad "#115 AC1 tools/list equals the allowlist: no allowlist (check-allowlist.sh --names)"
elif [[ "$listed" == "$MARTA_ALLOW" ]]; then ok "#115 AC1 #25 AC1 Marta's tools/list is exactly her allowlist ($(wc -w <<<"$listed") tools), without $WRITE_TOOLS or $ROLE_TOOLS"
else bad "#115 AC1 #25 AC1 Marta's tools/list is exactly her allowlist: got '$listed', want '$MARTA_ALLOW'"; fi

# AC2 (e2e): tools/call of a write tool is denied by the gateway and never reaches the stand-in.
# The stand-in counts calls per tool since it started (GET /calls), so compare before and after.
# Control: an allowed call made in between is counted.
calls() { k -n $P exec smoke-mcp-direct -- curl -sS -m 5 "${MOCK_URL%/v2/mcp}/calls" 2>&1; }
count() { printf '%s' "$1" | python3 -c 'import json, sys
try: print(json.load(sys.stdin).get(sys.argv[1], 0))
except Exception: print("?")' "$2"; }
if ! e2e; then echo "SKIP #115 AC2 a write tools/call is denied before upstream (e2e only: the VM never calls a write tool)"
else
  before="$(calls)"
  for tool in $WRITE_TOOLS; do
    out="$(post "$C" "$URL" "$SID" "$(call "$tool" 'project = ITS')")"
    got="$(text "$(tail -1 <<<"$out")")" code="$(head -1 <<<"$out" | cut -d' ' -f1)"
    if [[ "$got" != *auth-ok* ]] && { [[ "$got" == error:* ]] || ((code >= 400)); }; then
      ok "#115 AC2 tools/call $tool is denied (HTTP $code, ${got:-no JSON-RPC result})"
    else bad "#115 AC2 tools/call $tool is denied: HTTP $code '$got'"; fi
  done
  post "$C" "$URL" "$SID" "$(call getJiraIssue 'project = ITS')" >/dev/null # control
  after="$(calls)"
  delta() { echo $(($(count "$after" "$1") - $(count "$before" "$1"))); }
  if [[ "$before$after" == *'?'* || "$(count "$after" getJiraIssue)" == '?' ]] || (($(delta getJiraIssue) < 1)); then
    bad "#115 AC2 the stand-in records no write call: its counter missed the allowed getJiraIssue call ('$before' -> '$after')"
  else
    rec=""; for tool in $WRITE_TOOLS; do (($(delta "$tool") == 0)) || rec+=" $tool"; done
    if [[ -z "$rec" ]]; then ok "#115 AC2 the stand-in recorded no call of $WRITE_TOOLS (and recorded the allowed getJiraIssue)"
    else bad "#115 AC2 the stand-in recorded calls of:$rec ('$before' -> '$after')"; fi
  fi
fi

# AC3: the allowlist is one manifest; the static check rejects any write-verb name. Negative
# control: the same manifest with createJiraIssue added fails the check.
tmp="$(mktemp)"
sed 's/"searchJiraIssuesUsingJql"/"searchJiraIssuesUsingJql", "createJiraIssue"/' manifests/tool-allowlist.yaml >"$tmp"
if ! out="$(./check-allowlist.sh 2>&1)"; then bad "#115 AC3 the allowlist manifest passes the static check: $out"
elif ! grep -q createJiraIssue "$tmp"; then bad "#115 AC3 static check (control: couldn't add a write tool to a copy)"
elif ./check-allowlist.sh "$tmp" >/dev/null 2>&1; then bad "#115 AC3 the static check fails on a write tool: a copy with createJiraIssue passed"
else ok "#115 AC3 the allowlist lives in manifests/tool-allowlist.yaml; the static check passes it and rejects a write tool"; fi
rm -f "$tmp"

# AC4 (VM): Rovo's tools/list through the gateway has no tool outside the allowlist.
if e2e; then echo "SKIP #115 AC4 Rovo's tools/list stays inside the allowlist (VM only)"
elif [[ -z "$listed" ]]; then bad "#115 AC4 Rovo's tools/list stays inside the allowlist: empty tools/list"
elif extra="$(comm -23 <(tr ' ' '\n' <<<"$listed") <(tr ' ' '\n' <<<"$ALLOW"))"; [[ -z "$extra" ]]; then
  ok "#115 AC4 Rovo's tools/list through the gateway has only allowlisted tools: $listed"
else bad "#115 AC4 Rovo's tools/list has tools outside the allowlist: $(tr '\n' ' ' <<<"$extra")"; fi

# #24: contoso-hr federated behind /mcp with token exchange (ADR 0025).
# AC1: Marta's tools/list has contoso-hr's get_my_absences next to Rovo's (her role's rest: #25).
if [[ " $listed " == *" get_my_absences "* && " $listed " == *" getJiraIssue "* ]]; then
  ok "#24 AC1 tools/list with Marta's token has the Rovo read tools and contoso-hr's get_my_absences"
else bad "#24 AC1 tools/list has the Rovo read tools and contoso-hr's: got '$listed'"; fi
# employees <tools/call reply>: the sorted employees of the rows, "error: …", or "".
employees() {
  printf '%s' "$1" | python3 -c 'import json, sys
try:
    m = json.load(sys.stdin)
    if "error" in m: print("error: " + m["error"]["message"]); sys.exit()
    r = m["result"]
    rows = r["structuredContent"]["result"] if "structuredContent" in r else json.loads(r["content"][0]["text"])
    print(("error: " if r.get("isError") else "") + ",".join(sorted({x["employee"] for x in rows})))
except Exception as e: print("")'
}
# AC2: get_my_absences through the gateway returns Marta's rows only. contoso-hr accepts only
# aud contoso-hr (the denial below), so this means the gateway sent an exchanged token.
session "$C"
out="$(post "$C" "$URL" "$SID" '{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"get_my_absences","arguments":{}}}')"
got="$(employees "$(tail -1 <<<"$out")")" ac24=0
if [[ "$got" == marta ]]; then ok "#24 AC2 tools/call get_my_absences through /mcp returns Marta's rows only"; ac24=1
else bad "#24 AC2 tools/call get_my_absences through /mcp returns Marta's rows: '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi

# AC3 (e2e): contoso-hr scaled to 0: Rovo still lists and answers. Control: its tools are gone.
if ! e2e; then echo "SKIP #24 AC3 Rovo answers with contoso-hr down (e2e only: never scale the VM)"
else
  k -n tools scale deployment/contoso-hr --replicas=0 >/dev/null 2>&1
  k -n tools wait pod -l app=contoso-hr --for=delete --timeout=60s >/dev/null 2>&1
  session "$C"
  down="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
  out="$(post "$C" "$URL" "$SID" "$(call searchJiraIssuesUsingJql 'project = ITS')")"
  got="$(text "$(tail -1 <<<"$out")")"
  if [[ " $down " == *" get_my_absences "* ]]; then
    echo "SKIP #24 AC3 Rovo answers with contoso-hr down (control: its tools are still listed: '$down')"
  elif [[ " $down " == *" searchJiraIssuesUsingJql "* && "$got" == "mock searchJiraIssuesUsingJql auth-ok" ]]; then
    ok "#24 AC3 with contoso-hr at 0 replicas, Rovo tools still list ($(wc -w <<<"$down")) and answer; HR tools hidden"
  else bad "#24 AC3 with contoso-hr down Rovo still lists and answers: tools '$down', call '$got' ($(tr '\n' ' ' <<<"$out" | cut -c1-200))"; fi
  k -n tools scale deployment/contoso-hr --replicas=1 >/dev/null 2>&1
  k -n tools rollout status deployment/contoso-hr --timeout=120s >/dev/null 2>&1
fi

# #25: MCP tool rules by role (manifests/tool-allowlist.yaml). AC1 is with #115 AC1 above.
# AC2: Marta's direct tools/call get_salary_bands is a JSON-RPC error from the gateway; had it
# reached contoso-hr, its own refusal would be a tool result (isError). Control: Ana (hr) gets rows.
SALARY='{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"get_salary_bands","arguments":{}}}'
bands() { # tools/call reply -> number of band rows of a successful result, "" otherwise
  printf '%s' "$1" | python3 -c 'import json, sys
try:
    r = json.load(sys.stdin)["result"]
    rows = r["structuredContent"]["result"] if "structuredContent" in r else json.loads(r["content"][0]["text"])
    print("" if r.get("isError") else len(rows))
except Exception: print("")'
}
session "$C"
out="$(post "$C" "$URL" "$SID" "$SALARY")"
marta="$(tail -1 <<<"$out")"
BEARER="$(ct_mint '' ana)"; session "$C"; ana="$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$SALARY")")"; unset BEARER
n="$(bands "$ana")"
if [[ "${n:-0}" -gt 0 ]]; then ok "#25 AC2 Ana's (hr) tools/call get_salary_bands returns $n bands"
else bad "#25 AC2 Ana's (hr) tools/call get_salary_bands returns bands: $(cut -c1-200 <<<"$ana")"; fi
if [[ "${n:-0}" -le 0 ]]; then echo "SKIP #25 AC2 Marta's get_salary_bands is denied at the gateway (control: Ana's call failed)"
elif [[ "$(text "$marta")" == *"unknown resource"* && -z "$(iserr "$marta")" ]]; then
  ok "#25 AC2 Marta's tools/call get_salary_bands is denied at the gateway ($(text "$marta")), not by contoso-hr"
else bad "#25 AC2 Marta's tools/call get_salary_bands is denied at the gateway: $(tr '\n' ' ' <<<"$out" | cut -c1-200)"; fi
# AC3: Luis (employee, manager, finance) sees every listed tool, team absences and bands included.
BEARER="$(ct_mint '' luis)"; session "$C"; luis="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"; unset BEARER
if ! e2e && [[ " $luis " == *" get_team_absences "* && " $luis " == *" get_salary_bands "* ]]; then
  ok "#25 AC3 Luis's tools/list has $ROLE_TOOLS"
elif [[ -n "$ALLOW" && "$luis" == "$ALLOW" ]]; then ok "#25 AC3 Luis's tools/list is the whole allowlist, with $ROLE_TOOLS"
else bad "#25 AC3 Luis's tools/list is the whole allowlist: got '$luis', want '$ALLOW'"; fi

# #27: revocation lags by the access token's lifetime (offline JWT validation). Ana logs in and
# calls get_salary_bands (control); her hr role is removed; a refresh_token grant re-reads her
# roles, so the new token neither lists nor calls it (AC1), while the old one still does (AC2).
# Never on the VM: it changes a real user. The role is restored here and on exit.
if ! e2e; then echo "SKIP #27 AC1 AC2 role revocation after token refresh (e2e only: never edit the VM's users)"
else
  read -r old refresh <<<"$(ct_login ana)"
  BEARER="$old"; session "$C"; before="$(bands "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$SALARY")")")"
  if [[ "${before:-0}" -le 0 || -z "$refresh" ]]; then echo "SKIP #27 AC1 AC2 role revocation (control: Ana's token couldn't call get_salary_bands: '$before')"
  elif HR_REVOKED=1 && ! ct_role remove ana hr; then bad "#27 AC1 remove Ana's hr role via the admin API"
  else
    new="$(ct_renew "$refresh")"
    BEARER="$new"; session "$C"; nlist="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
    ncall="$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$SALARY")")"
    if [[ -z "$new" || " $nlist " != *" get_my_absences "* ]]; then bad "#27 AC1 Ana's refreshed token lists her tools (control): token ${new:+ok}, tools '$nlist'"
    elif [[ " $nlist " == *" get_salary_bands "* ]]; then bad "#27 AC1 Ana's refreshed token no longer lists get_salary_bands: '$nlist'"
    elif [[ "$(text "$ncall")" == *"unknown resource"* && -z "$(iserr "$ncall")" ]]; then
      ok "#27 AC1 after removing Ana's hr role, her refreshed token neither lists nor calls get_salary_bands (denied at the gateway)"
    else bad "#27 AC1 Ana's refreshed token can't call get_salary_bands: $(cut -c1-200 <<<"$ncall")"; fi
    BEARER="$old"; session "$C"; olist="$(names "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$LIST")")")"
    n="$(bands "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$SALARY")")")"
    if [[ " $olist " == *" get_salary_bands "* && "${n:-0}" -gt 0 ]]; then
      ok "#27 AC2 Ana's token minted before the change still lists and calls get_salary_bands ($n bands) until it expires"
    else bad "#27 AC2 Ana's old token still works until it expires: tools '$olist', bands '$n'"; fi
    ct_role add ana hr && HR_REVOKED=""
  fi
  unset BEARER old refresh new
fi

# #129: the gateway binds every Rovo call to the site in ConfigMap lab-settings (ADR 0020).
# AC1 / #139 AC5: check-site.sh accepts the owner's site and fails clearly when the ConfigMap is
# missing (tools has none) or isn't a UUID.
F=flux-system
if ! out="$(./check-site.sh $F 2>&1)"; then bad "#129 AC1 #139 AC5 check-site.sh accepts the site: ConfigMap lab-settings in $F isn't accepted ($out)"
elif out="$(./check-site.sh tools 2>&1)"; then bad "#129 AC1 check-site.sh fails when the ConfigMap is missing: passed in tools"
elif ! grep -q 'lab-settings' <<<"$out" || ! grep -q '#152' <<<"$out"; then bad "#129 AC1 check-site.sh fails with a clear message: '$out'"
elif ./check-site.sh --value other-site || ./check-site.sh --value 00000000-0000-0000-0000-000000000000; then
  bad "#129 AC1 check-site.sh rejects a value that isn't a site UUID: accepted 'other-site' or the nil UUID"
else ok "#129 AC1 #139 AC5 check-site.sh accepts the site in $F, fails clearly without the ConfigMap, rejects non-UUIDs and the nil UUID"; fi
site="$(k -n $F get configmap lab-settings -o jsonpath='{.data.cloudId}' 2>&1)"

# #139 AC3: Flux substituted ${cloudId}: the applied rovo-mcp-tenant holds lab-settings' value,
# a valid site, and no ${ is left.
tr_expr="$(k -n $P get agentgatewaypolicy rovo-mcp-tenant -o jsonpath='{.spec.backend.mcp.guardrails.processors[0].expression.transform}' 2>&1)"
# shellcheck disable=SC2016 # the literal text ${ must be gone
if ./check-site.sh --value "$site" && [[ "$tr_expr" == *"'cloudId': '$site'"* && "$tr_expr" != *'${'* ]]; then
  ok "#139 AC3 the applied rovo-mcp-tenant sets cloudId to lab-settings' value $site"
else bad "#139 AC3 the applied rovo-mcp-tenant sets cloudId to lab-settings' value '$site': $(tr -s ' \n' ' ' <<<"$tr_expr" | cut -c1-200)"; fi

# #139 AC3 (e2e): without the ConfigMap the Kustomization is not Ready and names it. A throwaway
# copy of rovo-mcp in tools (no lab-settings there; Flux reads substituteFrom from the object's
# own namespace) must fail its build before applying anything. Control: rovo-mcp itself is Ready.
if ! e2e; then echo "SKIP #139 AC3 a Kustomization without lab-settings is not Ready and names it (e2e only)"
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
  if [[ "$ready" != True ]]; then bad "#139 AC3 a Kustomization without lab-settings is not Ready: control failed, rovo-mcp is not Ready ($ready)"
  else
    got="$(nosite)"
    if [[ "$got" == False\|*lab-settings*\| ]]; then ok "#139 AC3 without ConfigMap lab-settings the Kustomization is not Ready, applies nothing, and names it: $(cut -d'|' -f2 <<<"$got")"
    else bad "#139 AC3 without ConfigMap lab-settings the Kustomization is not Ready and names it: '$got'"; fi
    # A lab-settings without key cloudId fails too (StrictPostBuildSubstitutions), never "".
    k -n tools create configmap lab-settings --from-literal=otherKey=x >/dev/null 2>&1
    got="$(nosite)"
    k -n tools delete configmap lab-settings --ignore-not-found >/dev/null 2>&1
    if [[ "$got" == False\|*cloudId*\| ]]; then ok "#139 AC3 with lab-settings lacking key cloudId the Kustomization is not Ready, applies nothing, and names it: $(cut -d'|' -f2 <<<"$got")"
    else bad "#139 AC3 with lab-settings lacking key cloudId the Kustomization is not Ready and names it: '$got'"; fi
  fi
fi

# AC2 (e2e): a call without cloudId and one with another site both reach the stand-in with the
# ConfigMap's value. Control: the stand-in recorded both calls at all.
if ! e2e; then echo "SKIP #129 AC2 the stand-in receives the configured cloudId (e2e only; AC3 on the VM)"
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
    bad "#129 AC2 the stand-in receives the configured cloudId: it didn't record the calls ('$got')"
  elif [[ "$got" == "$site $site" ]]; then ok "#129 AC2 calls without cloudId and with cloudId 'other-site' both reach the stand-in with the configured site $site"
  else bad "#129 AC2 the stand-in receives the configured cloudId: got '$got' (without, with 'other-site'), want '$site $site'"; fi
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
if [[ "$got" == "?" ]]; then bad "#129 AC2 tools/list hides cloudId: no tools/list result (control)"
elif [[ "$got" == none ]]; then ok "#129 AC2 tools/list through the gateway shows no cloudId parameter"
else bad "#129 AC2 tools/list hides cloudId: still in $got"; fi

# AC3 (VM): one real read through the gateway, without cloudId. Catches a token without scopes,
# a wrong site or data that isn't loaded (#118 found the first one only by hand).
if e2e; then echo "SKIP #129 AC3 real getJiraIssue ITS-1 through the gateway (VM only)"
else
  session "$C"
  reply="$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$(issue_call ITS-1)")")"
  got="$(text "$reply")"
  if [[ "$(iserr "$reply")" == false && "$got" == *"VPN drops every 10 minutes from home"* ]]; then
    ok "#129 AC3 getJiraIssue ITS-1 without cloudId returns the fixture's summary through the gateway"
  else bad "#129 AC3 getJiraIssue ITS-1 without cloudId returns the fixture: isError '$(iserr "$reply")', '$(cut -c1-200 <<<"$got")'"; fi
fi

# #217: web_search (platform/web-search, catalog auth: none: no credential to the server) through
# /mcp. AC1: Marta's call returns result URLs (e2e: the SearXNG stand-in's) and, e2e, its span has
# gen_ai.tool.name=web_search and enduser.pseudo.id = her token's sub (the gateway's span; the
# server's own SDK span in the same trace has the tool name but no user). Denial: the same call
# without a token gets 401 from the gateway (control: AC1 with one).
WS_CALL='{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"web_search","arguments":{"query":"kubernetes release"}}}'
TID3="$(hex 16)"
session "$C"
urls="$(text "$(tail -1 <<<"$(post "$C" "$URL" "$SID" "$WS_CALL" -H "traceparent: 00-$TID3-$(hex 8)-01")")" | python3 -c 'import json, sys
try: print(" ".join(r["url"] for r in json.loads(sys.stdin.read())["results"]))
except Exception: print("")')"
ws=0
if e2e && [[ "$urls" == "https://news.example.org/fake-1 "* ]]; then ws=1
elif ! e2e && [[ "$urls" == http* ]]; then ws=1; fi
if ((ws)); then ok "#217 AC1 Marta's web_search through /mcp returns $(wc -w <<<"$urls") result URLs (first: ${urls%% *})"
else bad "#217 AC1 Marta's web_search through /mcp returns result URLs: got '$urls'"; fi
if ! e2e; then echo "SKIP #217 AC1 the web_search span carries the user's pseudonymous id (e2e only: trace stand-in)"
elif ((ws == 0)); then echo "SKIP #217 AC1 the web_search span carries the user's pseudonymous id (control: the call failed)"
else
  ct_refresh
  sub="$(python3 -c 'import base64, json, sys
p = sys.argv[1].split(".")[1]; print(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))).get("sub", ""))' "$CT_TOKEN" 2>/dev/null)"
  # jtrace returns once any tool span is in; the gateway's may land a batch later than the server's.
  for _ in 1 2 3 4 5; do
    got="$(jtrace "$TID3" | python3 -c 'import json, sys
try: t = json.load(sys.stdin)["data"][0]
except Exception: print("none"); sys.exit()
tags = lambda s: {x["key"]: x["value"] for x in s.get("tags", [])}
g = [x for x in map(tags, t["spans"]) if x.get("gen_ai.tool.name") == "web_search"]
print(*[x["enduser.pseudo.id"] for x in g if "enduser.pseudo.id" in x][:1] or ["none of %d web_search spans has one" % len(g)])')"
    [[ "$got" == "$sub" ]] && break; sleep 3
  done
  if [[ -n "$sub" && "$got" == "$sub" ]]; then ok "#217 AC1 trace $TID3: span with gen_ai.tool.name=web_search and enduser.pseudo.id = Marta's sub"
  else bad "#217 AC1 trace $TID3: web_search span with Marta's sub: got '$got'"; fi
fi
got="$(k -n $P exec "$C" -- curl -sS -m 10 -o /dev/null -w '%{http_code}' -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' -d "$WS_CALL" "$URL" 2>&1)"
if ((ws == 0)); then echo "SKIP #217 web_search without a token gets 401 (control: AC1 with a token failed)"
elif [[ "$got" == 401 ]]; then ok "#217 web_search through /mcp without a token gets 401 (with Marta's: results)"
else bad "#217 web_search through /mcp without a token gets 401: got '$got'"; fi

# #24 AC2 denial: contoso-hr rejects Marta's gateway token (aud lab-gateway) sent directly, from
# a probe with the proxy's label (contoso-hr admits only that). Control: the call through /mcp
# above. Repeats contoso-hr's AC3 so this run alone proves /mcp exchanged the token (e2e smokes
# no deps). Last gateway-related check: no /mcp call follows the probe.
if ((ac24 == 0)); then echo "SKIP #24 AC2 contoso-hr rejects the user's gateway token (control: the /mcp call failed)"
else
  start_probe smoke-mcp-proxylike "gateway.networking.k8s.io/gateway-name=lab-gateway"
  k -n $P wait pod/smoke-mcp-proxylike --for=condition=Ready --timeout=120s >/dev/null 2>&1; sleep "$SETTLE"
  ct_refresh
  got="$(k -n $P exec smoke-mcp-proxylike -- curl -sS -m 10 -o /dev/null -w '%{http_code}' -H "authorization: Bearer $CT_TOKEN" \
    -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_my_absences","arguments":{}}}' "$HR_URL" 2>&1)"
  k -n $P delete pod smoke-mcp-proxylike --ignore-not-found --timeout=60s >/dev/null 2>&1
  if [[ "$got" == 401 ]]; then ok "#24 AC2 contoso-hr rejects Marta's un-exchanged gateway token (401), so /mcp sent an exchanged one"
  else bad "#24 AC2 contoso-hr rejects Marta's gateway token sent directly: HTTP '$got'"; fi
fi

# #139 AC2: Kustomization rovo-mcp is Ready only once the backend is Accepted, the route has
# ResolvedRefs and both policies are Attached (healthCheckExprs; kstatus reads none of these).
# The policies are also checked here directly.
exprs="$(k -n flux-system get kustomization rovo-mcp -o jsonpath='{range .spec.healthCheckExprs[*]}{.kind} {end}' 2>&1)"
att=""
for pol in rovo-mcp-read-tools rovo-mcp-tenant; do
  att+="$(k -n $P get agentgatewaypolicy $pol -o jsonpath='{.status.ancestors[*].conditions[?(@.type=="Attached")].status}' 2>&1) "
done
if [[ "$exprs" == "AgentgatewayBackend HTTPRoute AgentgatewayPolicy " && "$att" == "True True " ]]; then
  ok "#139 AC2 Kustomization rovo-mcp health-checks lab-mcp Accepted, HTTPRoute ResolvedRefs, policies Attached (both Attached now)"
else bad "#139 AC2 Kustomization rovo-mcp health-checks backend, route and policies: exprs '$exprs', Attached '$att'"; fi
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/rovo-mcp || fail=1

exit $fail
