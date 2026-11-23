#!/usr/bin/env bash
# Open WebUI (hosted chat) + SearXNG (its web search) in agents (ADR 0018).
# The API checks run from a probe labelled lab.ai/chat-client=true, the way oauth2-proxy will
# call it, and sign in with X-Forwarded-Email as the admin owner@lab.xmunoz.dev (created at start;
# on the VM that is the owner's own account, so the smoke deletes the chat it creates).
# e2e only: a second user (pending), the Jaeger trace, private-IP and ingress helper probes.
# Open WebUI calls lab-gateway's keyed listener chat; other pods can't, a wrong key gets 401.
# A real web search (required on the VM; in e2e only if the host has internet).
# The probes carry label smoke=open-webui and are deleted on exit.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
A=agents
P=platform
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
ADMIN=owner@lab.xmunoz.dev
OW=http://open-webui:8080
GWURL=http://lab-gateway.$P.svc.cluster.local:8080/v1
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
# Where a failed internet control must not hide a check: the VM and CI runners have direct internet.
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }
CHAT_ID=""
TOKEN=""
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  if [[ -n "$CHAT_ID" && -n "$TOKEN" ]]; then api DELETE "/api/v1/chats/$CHAT_ID" "$TOKEN" >/dev/null 2>&1; fi
  k -n $A delete pod -l smoke=open-webui --ignore-not-found --timeout=60s >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# Probes: restricted-compliant, with the labels under test.
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
start_probe() { # name labels [image [command-json [pod-securityContext-json]]]
  local img="${3:-$IMAGE}" cmd="${4:-[\"sleep\",\"900\"]}" psc="${5:-{\}}"
  k -n $A run "$1" --image="$img" --restart=Never --labels="smoke=open-webui,$2" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"securityContext":'"$psc"',"containers":[{"name":"c","image":"'"$img"'","command":'"$cmd"','"$spec"'}]}}' >/dev/null 2>&1
}
start_probe smoke-chat "lab.ai/chat-client=true" "$CURL_IMAGE"
start_probe smoke-none "role=other"
probes=(smoke-chat smoke-none)
if e2e; then
  start_probe smoke-target "smoke-role=egress-target" "$IMAGE" '["httpd","-f","-p","443","-h","/tmp"]' \
    '{"sysctls":[{"name":"net.ipv4.ip_unprivileged_port_start","value":"0"}]}'
  start_probe smoke-egress-ctl "smoke-role=egress-control"
  # May send to listener chat (e2e policy) and carries Open WebUI's gateway label.
  start_probe smoke-chat-key "smoke-role=egress-control,lab.ai/gateway-chat-client=true" "$CURL_IMAGE"
  probes+=(smoke-target smoke-egress-ctl smoke-chat-key)
fi
for p in "${probes[@]}"; do k -n $A wait "pod/$p" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"

# tcp <probe pod> <host> <port>: OPEN or CLOSED (busybox nc). ptcp <deployment> <host> <port>: the
# same from inside an app pod (both images have python3).
tcp() { k -n $A exec "$1" -- sh -c "nc -z -w 5 $2 $3 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }
ptcp() {
  k -n $A exec "deploy/$1" -- python3 -c 'import socket, sys
s = socket.socket(); s.settimeout(5)
try: s.connect((sys.argv[1], int(sys.argv[2]))); print("OPEN")
except Exception: print("CLOSED")' "$2" "$3" 2>&1 | tail -1
}
# api <method> <path> [token] [json body] [X-Forwarded-Email]: from the chat client; prints the
# body, then the HTTP status on the last line (000 = no connection).
api() {
  local args=(-sS -m 90 -X "$1" -w '\n%{http_code}')
  [[ -n "${3:-}" ]] && args+=(-H "Authorization: Bearer $3")
  [[ -n "${4:-}" ]] && args+=(-H 'content-type: application/json' -d "$4")
  [[ -n "${5:-}" ]] && args+=(-H "X-Forwarded-Email: $5")
  k -n $A exec smoke-chat -- curl "${args[@]}" "$OW$2" 2>&1
}
code() { tail -1 <<<"$1"; }
# jq-like: py <python expression over d> reads the body (all but the last line) of an api answer.
py() {
  sed '$d' | python3 -c 'import json, sys
try: d = json.loads(sys.stdin.read())
except Exception: print("<not json>"); sys.exit()
try: r = eval(sys.argv[1])
except Exception as e: r = "<" + type(e).__name__ + ">"
print(json.dumps(r) if isinstance(r, (list, dict)) else r)' "$1"
}
brief() { sed '$d' <<<"$1" | tr '\n' ' ' | cut -c1-160; }
# signin <email>: "<role> <token>" (or "- -" plus the answer on failure). Retries while the pod starts.
signin() {
  local out
  for _ in 1 2 3; do
    out="$(api POST /api/v1/auths/signin "" '{"email":"","password":""}' "$1")"
    [[ "$(code "$out")" == 200 ]] && break
    sleep 5
  done
  if [[ "$(code "$out")" == 200 ]]; then py 'd["role"] + " " + d["token"]' <<<"$out"
  else echo "- - $(code "$out") $(brief "$out")"; fi
}

# ---------------------------------------------------------------- trusted-header auth
# Before any other API check: every later one needs the admin's token.
out="$(api POST /api/v1/auths/signin "" '{"email":"","password":""}')"
m="$(api GET /api/models)"
c="$(api GET /api/v1/chats/)"
if [[ "$(code "$out")" == 400 && "$(code "$m")" == 401 && "$(code "$c")" == 401 ]]; then
  ok "without the header: sign-in 400, /api/models 401, /api/v1/chats/ 401"
else bad "without the header: sign-in 400, /api/models 401, chats 401: got $(code "$out") $(code "$m") $(code "$c")"; fi
read -r role TOKEN rest <<<"$(signin "$ADMIN")"
if [[ "$role" == admin ]]; then ok "X-Forwarded-Email $ADMIN gets a session as admin"
else bad "X-Forwarded-Email $ADMIN gets a session as admin: got '$role' $rest"; TOKEN=""; fi
if ! e2e; then echo "SKIP a second user is pending (e2e only: no extra users on the VM)"
else
  read -r role2 tok2 rest <<<"$(signin "smoke-user@contoso.example")"
  m2="$(api GET /api/models "$tok2")"
  if [[ "$role2" == pending && "$(code "$m2")" == 401 ]]; then ok "a second user is pending and can't list models (401)"
  else bad "a second user is pending and can't list models: '$role2' $rest, models $(code "$m2")"; fi
fi
if [[ -z "$TOKEN" ]]; then echo "SKIP a token doesn't work under another user's header (no admin token)"
else
  m="$(api GET /api/models "$TOKEN" "" "someone-else@contoso.example")"
  if [[ "$(code "$m")" == 401 ]]; then ok "the admin's token is refused under another user's header (401)"
  else bad "the admin's token is refused under another user's header: $(code "$m")"; fi
fi

# ---------------------------------------------------------------- models via lab-gateway
m="$(api GET /api/models "$TOKEN")"
ids="$(py '" ".join(sorted(x["id"] for x in d["data"]))' <<<"$m")"
dm="$(api GET /api/config "$TOKEN" | py 'd["default_models"]')"
if [[ "$(code "$m")" == 200 && "$ids" == "coder fast judge" && "$dm" == coder ]]; then
  ok "models are exactly coder fast judge; default coder"
else bad "models exactly coder fast judge, default coder: $(code "$m") '$ids', default '$dm'"; fi
t0="$(date +%s)"
out="$(api POST /api/chat/completions "$TOKEN" '{"model":"fast","stream":false,"messages":[{"role":"user","content":"Reply with one word: ok"}]}')"
reply="$(py '" ".join((d["choices"][0]["message"]["content"] or "").split())[:80]' <<<"$out")"
chat_ok=0
if [[ "$(code "$out")" == 200 ]] && { if e2e; then [[ "$reply" == "mock groq-"* ]]; else [[ -n "$reply" && "$reply" != "<"* ]]; fi; }; then
  ok "a chat on fast through Open WebUI gets '$reply'"; chat_ok=1
else bad "a chat on fast through Open WebUI: $(code "$out") '$reply' $(brief "$out")"; fi
if ! e2e; then echo "SKIP the gateway traced the chat (e2e reads Jaeger; on the VM see Grafana)"
elif ((chat_ok == 0)); then echo "SKIP the gateway traced the chat (control: the chat failed)"
else
  # A lab-gateway trace since t0 whose LLM span is alias fast from client.address = Open WebUI's pod
  # IP. Jaeger 2.x search is the v3 API (OTLP JSON).
  ip="$(k -n $A get pods -l app=open-webui -o jsonpath='{.items[0].status.podIP}' 2>/dev/null)"
  from="$(date -u -d "@$((t0 - 5))" +%Y-%m-%dT%H:%M:%SZ)"
  found=""
  for _ in $(seq 1 15); do
    to="$(date -u -d '+1 min' +%Y-%m-%dT%H:%M:%SZ)"
    tr="$(k get --raw "/api/v1/namespaces/observability/services/http:jaeger:16686/proxy/api/v3/traces?query.service_name=lab-gateway&query.start_time_min=$from&query.start_time_max=$to&query.search_depth=50" 2>/dev/null)"
    found="$(python3 -c 'import json, sys
try: rs = json.loads(sys.argv[1])["result"]["resourceSpans"]
except Exception: rs = []
for r in rs:
    for ss in r.get("scopeSpans", []):
        for s in ss.get("spans", []):
            a = {x["key"]: list(x["value"].values())[0] for x in s.get("attributes", [])}
            if a.get("agw.ai.original_model") == "fast" and a.get("client.address") == sys.argv[2]:
                print(s["traceId"]); sys.exit()' "$tr" "$ip")"
    [[ -n "$found" ]] && break
    sleep 3
  done
  if [[ -n "$found" ]]; then ok "Jaeger has the gateway trace $found (alias fast, client $ip)"
  else bad "Jaeger has a lab-gateway trace for fast from Open WebUI ($ip): none found"; fi
fi

# ---------------------------------------------------------------- features off, search on
cfg="$(api GET /api/config "$TOKEN")"
want_off=(enable_code_execution enable_code_interpreter enable_direct_connections enable_community_sharing enable_image_generation enable_signup enable_login_form enable_version_update_check enable_plugins enable_tools enable_functions enable_memories enable_automations enable_api_keys)
feat="$(sed '$d' <<<"$cfg" | python3 -c 'import json, sys
try: f = json.loads(sys.stdin.read())["features"]
except Exception: f = {}
print(" ".join("%s=%s" % (k, str(f.get(k)).lower()) for k in sys.argv[1:]))' "${want_off[@]}" enable_web_search auth_trusted_header)"
want="$(for f in "${want_off[@]}"; do printf '%s=false ' "$f"; done)enable_web_search=true auth_trusted_header=true"
if [[ "$feat" == "$want" ]]; then ok "/api/config: code execution, interpreter, direct connections, sharing, images, signup, login form, update check, plugins/tools/functions, memories, automations, API keys off; web search and trusted header on"
else bad "/api/config features: want '$want', got '$feat'"; fi

# ---------------------------------------------------------------- history on a PVC
title="smoke-$(od -An -tx1 -N4 /dev/urandom | tr -d ' \n')"
out="$(api POST /api/v1/chats/new "$TOKEN" '{"chat":{"title":"'"$title"'","messages":[]}}')"
CHAT_ID="$(py 'd["id"]' <<<"$out")"
if [[ "$(code "$out")" != 200 || -z "$CHAT_ID" || "$CHAT_ID" == "<"* ]]; then
  bad "a chat survives a restart: creating it failed: $(code "$out") $(brief "$out")"; CHAT_ID=""
else
  # Delete the pod (Recreate: the ReplicaSet starts a new one on the same PVC) rather than
  # `rollout restart`, which patches the Deployment: the VM verify identity may only touch pods.
  old_pod="$(k -n $A get pods -l app=open-webui -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
  k -n $A delete pod -l app=open-webui --wait=true --timeout=120s >/dev/null 2>&1
  for _ in $(seq 1 60); do
    new_pod="$(k -n $A get pods -l app=open-webui -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
    [[ -n "$new_pod" && "$new_pod" != "$old_pod" ]] && break; sleep 2
  done
  k -n $A wait pod -l app=open-webui --for=condition=Ready --timeout=300s >/dev/null 2>&1
  sleep "$SETTLE"
  read -r role TOKEN rest <<<"$(signin "$ADMIN")"
  list="$(api GET /api/v1/chats/ "$TOKEN")"
  if [[ "$(code "$list")" == 200 ]] && py '[c["id"] for c in d]' <<<"$list" | grep -qF "\"$CHAT_ID\""; then
    ok "chat '$title' is still listed after its pod is replaced"
  else bad "chat '$title' is still listed after its pod is replaced: $(code "$list") $(brief "$list")"; fi
fi

# ---------------------------------------------------------------- SearXNG
sx="$(k -n $A exec deploy/open-webui -- python3 -c 'import json, urllib.request
r = urllib.request.urlopen("http://searxng:8080/search?q=kubernetes&format=json", timeout=30)
d = json.load(r); print("json", type(d.get("results")).__name__, len(d["results"]))' 2>&1 | tail -1)"
if [[ "$sx" == "json list "* ]]; then ok "SearXNG answers JSON to Open WebUI's pod ($sx results)"
else bad "SearXNG answers JSON to Open WebUI's pod: $sx"; fi

# ---------------------------------------------------------------- NetworkPolicies
node="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}' 2>/dev/null)"
gw="$(ptcp open-webui lab-gateway.$P.svc 8080)"
sxc="$(ptcp open-webui searxng 8080)"
if [[ "$gw" == OPEN && "$sxc" == OPEN ]]; then ok "Open WebUI reaches lab-gateway:8080 (chat) and searxng:8080"
else bad "Open WebUI reaches lab-gateway:8080 ($gw) and searxng:8080 ($sxc)"; fi
if [[ "$gw" != OPEN ]]; then echo "SKIP Open WebUI can't reach the node, the API server or other namespaces (control failed)"
else
  open=""
  for t in "$node 6443" "$node 10250" "kubernetes.default.svc 443" "otel-collector.observability.svc 4317"; do
    [[ "$(ptcp open-webui "${t% *}" "${t#* }")" == OPEN ]] && open+=" $t"
  done
  # Keycloak and its Postgres once deployed: every Service port in identity.
  idsvc="$(k -n identity get services -o jsonpath='{range .items[*]}{.metadata.name}.identity.svc {.spec.ports[0].port}{"\n"}{end}' 2>/dev/null)"
  while read -r h p; do [[ -n "$h" && "$(ptcp open-webui "$h" "$p")" == OPEN ]] && open+=" $h:$p"; done <<<"$idsvc"
  if [[ -z "$open" ]]; then ok "Open WebUI can't reach the node (6443, 10250), the API server, the collector${idsvc:+ or identity ($(wc -l <<<"$idsvc") Services)}"
  else bad "Open WebUI can't reach the node, API server, collector or identity: open$open"; fi
  [[ -z "$idsvc" ]] && echo "SKIP Open WebUI can't reach Keycloak or Postgres (nothing in identity yet)"
fi
pub="$(ptcp searxng 1.1.1.1 443)"
if [[ "$pub" == OPEN ]]; then ok "SearXNG reaches public 1.1.1.1:443"
elif strict; then bad "SearXNG reaches public 1.1.1.1:443: $pub"
else echo "SKIP SearXNG reaches public 1.1.1.1:443 (no direct internet here: $pub)"; fi
if [[ "$pub" != OPEN ]]; then echo "SKIP Open WebUI can't reach the internet (control: SearXNG can't either)"
elif [[ "$(ptcp open-webui 1.1.1.1 443)" == CLOSED ]]; then ok "Open WebUI can't reach the internet (1.1.1.1:443; SearXNG can)"
else bad "Open WebUI can't reach the internet: it reached 1.1.1.1:443"; fi
if [[ "$sxc" != OPEN ]]; then echo "SKIP SearXNG can't reach the node (control failed)"
elif [[ "$(ptcp searxng "$node" 10250)" == CLOSED && "$(ptcp searxng "$node" 6443)" == CLOSED && "$(ptcp searxng lab-gateway.$P.svc 8080)" == CLOSED ]]; then
  ok "SearXNG can't reach the node (6443, 10250) or lab-gateway"
else bad "SearXNG can't reach the node or lab-gateway: one is open"; fi
if ! e2e; then echo "SKIP SearXNG can't reach a private pod IP on 443 (e2e helper policies)"
else
  tip="$(k -n $A get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  if [[ -z "$tip" || "$(tcp smoke-egress-ctl "$tip" 443)" != OPEN ]]; then
    echo "SKIP SearXNG can't reach a private pod IP on 443 (control: target ${tip:-without IP} not reachable)"
  elif [[ "$(ptcp searxng "$tip" 443)" == CLOSED ]]; then ok "SearXNG can't reach a private pod IP on 443 ($tip; the control pod can)"
  else bad "SearXNG can't reach a private pod IP on 443: reached $tip"; fi
fi
# Ingress. Control: the labelled chat client connects. These two are egress-side facts (smoke-none
# has no egress in agents; a chat client may send to Open WebUI only). The ingress rules themselves
# are proven in e2e: smoke-egress-ctl may send to both apps, so its CLOSED is their ingress.
cc="$(tcp smoke-chat open-webui 8080)"
if [[ "$cc" != OPEN ]]; then echo "SKIP an unlabelled pod has no path to Open WebUI (control: the chat client got $cc)"
elif [[ "$(tcp smoke-none open-webui 8080)" == CLOSED && "$(tcp smoke-chat searxng 8080)" == CLOSED ]]; then
  ok "an unlabelled pod has no path to Open WebUI (agents default-deny); a chat client reaches it, but not SearXNG"
else bad "an unlabelled pod has no path to Open WebUI, a chat client none to SearXNG: one is open"; fi
ctl=""; e2e && ctl="$(tcp smoke-egress-ctl "$(k -n $A get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)" 443)"
if ! e2e; then echo "SKIP Open WebUI and SearXNG ingress reject unlabelled pods whose egress allows it (e2e helper policy)"
elif [[ "$cc" != OPEN || "$ctl" != OPEN ]]; then echo "SKIP Open WebUI and SearXNG ingress reject unlabelled pods (control: chat client $cc, control pod's egress $ctl)"
elif [[ "$(tcp smoke-egress-ctl open-webui 8080)" == CLOSED && "$(tcp smoke-egress-ctl searxng 8080)" == CLOSED ]]; then
  ok "Open WebUI and SearXNG ingress reject an unlabelled pod whose egress allows it (no header spoofing)"
else bad "Open WebUI and SearXNG ingress reject an unlabelled pod whose egress allows it: one is open"; fi

# ---------------------------------------------------------------- listener chat
# Control: the chat above went through chat with the right key. smoke-egress-ctl may send to the proxy
# on 8080 (e2e policy) but lacks the label, so CLOSED is the proxy's ingress rule; smoke-chat-key
# has the label and a wrong key, so 401 is the key policy.
if ! e2e; then echo "SKIP only Open WebUI reaches listener chat, a wrong key gets 401 (e2e helper policies)"
elif ((chat_ok == 0)); then echo "SKIP only Open WebUI reaches listener chat, a wrong key gets 401 (control: the chat failed)"
else
  un="$(tcp smoke-egress-ctl lab-gateway.$P.svc 8080)"
  wrong="not-the-chat-key"
  wk="$(k -n $A exec smoke-chat-key -- curl -sS -m 30 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $wrong" \
    -H 'content-type: application/json' -d '{"model":"fast","messages":[{"role":"user","content":"ok"}]}' "$GWURL/chat/completions" 2>&1)"
  if [[ "$un" == CLOSED ]]; then ok "an unlabelled pod can't connect to listener chat (Open WebUI's chat works)"
  else bad "an unlabelled pod can't connect to listener chat: $un"; fi
  if [[ "$wk" == 401 ]]; then ok "a labelled pod with a wrong key gets 401 on listener chat (Open WebUI's key: 200)"
  else bad "a labelled pod with a wrong key gets 401 on listener chat: '$wk'"; fi
fi

# ---------------------------------------------------------------- one web search
# Must return URLs on the VM. In e2e it depends on the host: CI runners have direct internet (real
# results), a sandbox may not; there "No results found" still proves Open WebUI -> SearXNG wiring.
urls=""
for _ in 1 2; do
  out="$(api POST /api/v1/retrieval/process/web/search "$TOKEN" '{"queries":["kubernetes"]}')"
  urls="$(py '" ".join(u for u in d.get("filenames", []) if str(u).startswith("http"))' <<<"$out")"
  [[ -n "$urls" && "$urls" != "<"* ]] && break
  e2e && break
  sleep 5
done
if [[ -n "$urls" && "$urls" != "<"* ]]; then ok "a real web search via SearXNG returns $(wc -w <<<"$urls") result URLs (first: ${urls%% *})"
elif e2e && [[ "$(code "$out")" == 404 ]] && grep -q "No results found from web search" <<<"$out"; then
  ok "Open WebUI's web search reaches SearXNG (no internet here, so 'No results found'; URLs are required on the VM)"
else bad "a web search via SearXNG returns result URLs: $(code "$out") $(brief "$out")"; fi

# ---------------------------------------------------------------- Flux applies it
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_ready platform/open-webui || fail=1

exit $fail
