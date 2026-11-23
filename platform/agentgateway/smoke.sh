#!/usr/bin/env bash
# lab-gateway in platform: only aliases coder/fast/judge answer, only labelled clients with a valid
# realm-contoso token (Strict JWT) get in, only the proxy reaches the providers, and the NodePort
# 30080 for the laptop's SSH tunnel answers on loopback only. A 429 or a hung provider fails over
# (e2e flips the mock per model). Provider quirks are absorbed: Gemini tool schemas and a trailing
# assistant message, Groq reasoning_content (2 real Gemini and 1 Groq call on the VM; the e2e mock
# rejects them like the providers do). Traces and metrics reach the collector, metadata only.
# Calls on http carry Marta's token (platform/keycloak/contoso-token.sh).
# Slow, wait-based checks run with SMOKE_FULL=1 only (nightly e2e --all; scripts/lib/smoke.sh).
# The network checks start long-lived probe pods (label smoke=agentgateway) and delete them on exit.
# With LAB_ENV=vm, calls the real providers (3 small requests per run).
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
CTRL_SEL=app.kubernetes.io/name=agentgateway,app.kubernetes.io/instance=agentgateway
PROXY_SEL=gateway.networking.k8s.io/gateway-name=lab-gateway
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=agentgateway --ignore-not-found --timeout=60s >/dev/null 2>&1
  ct_stop
  [[ "${LAB_ENV:-}" == e2e ]] && k -n platform exec deploy/llm-mock -- sh -c 'rm -f /tmp/429-* /tmp/hang-*' >/dev/null 2>&1
  # Deletes the ReferenceGrant in e2e; put it back even if smoke is interrupted.
  [[ "${LAB_ENV:-}" == e2e ]] && restore_grant
  return 0
}
# Flux owns the grant: ask Kustomization observability to re-apply it, so no lab-* field
# manager is left on it, and wait until it is back.
restore_grant() {
  k -n flux-system annotate --overwrite kustomization/observability "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1
  for _ in $(seq 1 60); do k -n observability get referencegrant agentgateway-tracing >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

SA=system:serviceaccount:$P:agentgateway
# A SubjectAccessReview, not `auth can-i --as`: the VM verify identity can't impersonate.
mine="$(can_as "$SA" create deployments $P apps)"
other="$(can_as "$SA" create deployments tools apps)"
if [[ "$mine" != yes ]]; then bad "controller can't create Deployments outside $P: control failed, can't in $P either ($mine)"
elif [[ "$other" == no ]]; then ok "controller can create Deployments in $P but not in tools"
else bad "controller can't create Deployments outside $P: tools says '$other'"; fi

# NetworkPolicies. Probes run from pods that have been up for $SETTLE s: a fresh pod is open
# until the policy controller programs it. Restricted-compliant, with the labels under test.
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
start_probe() { # namespace name labels [image [command-json [pod-securityContext-json]]]
  local img="${4:-$IMAGE}" cmd="${5:-[\"sleep\",\"600\"]}" psc="${6:-{\}}"
  k -n "$1" run "$2" --image="$img" --restart=Never --labels="smoke=agentgateway,$3" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"securityContext":'"$psc"',"containers":[{"name":"c","image":"'"$img"'","command":'"$cmd"','"$spec"'}]}}' >/dev/null 2>&1
}
# Controller-labelled probe without `agentgateway=agentgateway`, so the controller Service and
# ReplicaSet don't select it. Proxy-labelled probe with the class label the controller admits
# (the proxy Service also selects app.kubernetes.io/name, so it never routes to these probes).
start_probe $P smoke-ctrl "$CTRL_SEL"
start_probe $P smoke-proxy "$PROXY_SEL,gateway.networking.k8s.io/gateway-class-name=agentgateway"
start_probe $P smoke-none "role=other"
start_probe tools smoke-client "role=client"
# A gateway client (curl), and in e2e a private target listening on 443 plus its control.
start_probe $P smoke-gw-client "lab.ai/gateway-client=true" "$CURL_IMAGE"
probes=("$P/smoke-ctrl" "$P/smoke-proxy" "$P/smoke-none" tools/smoke-client "$P/smoke-gw-client")
# A curl pod in the node's network namespace, i.e. "on the VM" (where sshd lands the tunnel).
# hostNetwork needs a privileged namespace (the lab ones enforce baseline): lab-smoke (scripts/lib/smoke.sh).
k -n $SMOKE_NODE_NS run smoke-node --image="$CURL_IMAGE" --restart=Never --labels="smoke=agentgateway" \
  --overrides='{"spec":{"hostNetwork":true,"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$CURL_IMAGE"'","command":["sleep","600"],'"$spec"'}]}}' >/dev/null 2>&1
probes+=("$SMOKE_NODE_NS/smoke-node")
if [[ "${LAB_ENV:-}" == e2e ]]; then
  start_probe $P smoke-target "smoke-role=egress-target" "$IMAGE" '["httpd","-f","-p","443","-h","/tmp"]' \
    '{"sysctls":[{"name":"net.ipv4.ip_unprivileged_port_start","value":"0"}]}'
  start_probe $P smoke-egress-ctl "smoke-role=egress-control"
  probes+=("$P/smoke-target" "$P/smoke-egress-ctl")
fi
for p in "${probes[@]}"; do
  k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1
done
sleep "$SETTLE"
# Smoke-only copies of lab-cli in realm contoso (5 min and 10 s tokens), deleted on exit.
ct_start agentgateway || bad "smoke clients for Marta's tokens in realm contoso: couldn't create them"
# TCP connect test: prints OPEN or CLOSED.
tcp() { k -n "$1" exec "$2" -- sh -c "nc -z -w 5 $3 $4 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }
api="$(tcp $P smoke-ctrl kubernetes.default.svc 443)"
xds="$(tcp $P smoke-proxy agentgateway.$P.svc 9978)"
if [[ "$api" == OPEN ]]; then ok "controller pods can reach the API server"
else bad "controller pods can reach the API server: $api"; fi
if [[ "$xds" == OPEN ]]; then ok "proxy pods can reach the controller's xDS port 9978"
else bad "proxy pods can reach the controller's xDS port 9978: $xds"; fi
if [[ "$api" != OPEN || "$xds" != OPEN ]]; then
  echo "SKIP other platform pods reach neither (a control above failed, so blocking proves nothing)"
elif [[ "$(tcp $P smoke-none kubernetes.default.svc 443)" == CLOSED && "$(tcp $P smoke-none agentgateway.$P.svc 9978)" == CLOSED ]]; then
  ok "other platform pods reach neither the API server nor xDS"
else bad "other platform pods reach neither the API server nor xDS: one is open"; fi
# Blocked check: tools -> proxy. Control: the API server's service proxy reaches the listener
# from the node (not subject to pod NetworkPolicies) and gets agentgateway's answer.
control="$(k get --raw "/api/v1/namespaces/$P/services/http:lab-gateway:80/proxy/" -v=8 2>&1)"
if ! grep -q "route not found" <<<"$control"; then
  echo "SKIP a pod in tools can't reach the proxy (control: the listener didn't answer via the API server: $(grep -m1 -oE 'Response Status: .*' <<<"$control"))"
elif [[ "$(tcp tools smoke-client lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "a pod in tools can't reach the proxy (the listener answers via the API server)"
else bad "a pod in tools can't reach the proxy: tools reached lab-gateway:80"; fi

# ---------------------------------------------------------------- model aliases
GW=http://lab-gateway.$P.svc
TIMEOUT=10; [[ "${LAB_ENV:-}" == vm ]] && TIMEOUT=60
# Where a failed control must not hide a check: the VM and CI runners have direct internet.
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }
# name provider secret match.model of each concrete (Internal) model, then alias -> its
# priority-0 target (what serves it while every provider is healthy).
CONCRETE="groq-gpt-oss-20b Groq llm-groq openai/gpt-oss-20b
groq-gpt-oss-120b Groq llm-groq openai/gpt-oss-120b
groq-qwen-27b Groq llm-groq qwen/qwen3.8-27b
gemini-flash Gemini llm-gemini gemini-3.6-flash
gemini-flash-lite Gemini llm-gemini gemini-3.5-flash-lite
openrouter-gemma Openrouter llm-openrouter google/gemma-4-31b-it:free"
ALIASES="coder gemini-flash
fast groq-gpt-oss-20b
judge groq-gpt-oss-120b"
# chat <model> [<ns>/<pod> <base URL>]: POST /v1/chat/completions, by default from the gateway
# client; prints the body, then the HTTP status on the last line (000 = no connection). Retries
# 429/5xx twice (free tiers); CHAT_TRIES=1 sends exactly one request.
chat() {
  local body='{"model":"'"$1"'","max_tokens":1024,"messages":[{"role":"user","content":"Reply with one word: ok"}]}' out i
  local from="${2:-$P/smoke-gw-client}" base="${3:-$GW}" tries="${CHAT_TRIES:-3}"
  for ((i = 1; i <= tries; i++)); do
    ct_refresh
    out="$(k -n "${from%/*}" exec "${from#*/}" -- curl -sS -m "$TIMEOUT" -w '\n%{http_code}' -H "authorization: Bearer $CT_TOKEN" \
      -H 'content-type: application/json' -d "$body" "$base/v1/chat/completions" 2>&1)"
    [[ "$(tail -1 <<<"$out")" =~ ^(429|5..)$ ]] || break
    ((i < tries)) && sleep 10
  done
  printf '%s\n' "$out"
}
code() { tail -1 <<<"$1"; }
content() { sed '$d' <<<"$1" | python3 -c 'import json, sys
try: print(" ".join((json.load(sys.stdin)["choices"][0]["message"]["content"] or "").split())[:80])
except Exception: print("")'; }
brief() { sed '$d' <<<"$1" | tr '\n' ' ' | cut -c1-160; }

ct_refresh
ids="$(k -n $P exec smoke-gw-client -- curl -sS -m "$TIMEOUT" -H "authorization: Bearer $CT_TOKEN" "$GW/v1/models" 2>&1 | python3 -c 'import json, sys
try: print(" ".join(sorted(m["id"] for m in json.load(sys.stdin)["data"])))
except Exception as e: print("unparseable:", e)')"
if [[ "$ids" == "coder fast judge" ]]; then ok "GET /v1/models lists only coder fast judge"
else bad "GET /v1/models lists only coder fast judge: got '$ids'"; fi

# ---------------------------------------------------------------- JWT on listener http
# jchat <token>: one request for fast with that bearer ("" = no Authorization); prints the status.
jchat() {
  local h=(); [[ -n "$1" ]] && h=(-H "authorization: Bearer $1")
  k -n $P exec smoke-gw-client -- curl -sS -m "$TIMEOUT" -o /dev/null -w '%{http_code}' "${h[@]}" -H 'content-type: application/json' \
    -d '{"model":"fast","max_tokens":16,"messages":[{"role":"user","content":"ok"}]}' "$GW/v1/chat/completions" 2>&1
}
# The controller fetches the JWKS after the policy appears (retries every 15 s): until then, 401.
ct_refresh
for _ in $(seq 1 30); do [[ "$(jchat "$CT_TOKEN")" == 401 ]] || break; sleep 3; done
# Check 1: no token -> 401; control: Marta's token -> 200.
with="$(jchat "$CT_TOKEN")"; without="$(jchat "")"
if [[ "$with" != 200 ]]; then bad "listener http: Marta's token gets 200 (control): got '$with'"
elif [[ "$without" == 401 ]]; then ok "listener http: no token -> 401; Marta's token -> 200"
else bad "listener http: no token -> 401: got '$without'"; fi
# Check 2: a 10 s token works at once (control), not with its signature altered, nor once expired
# (v1.7.0 allows 60 s leeway: wait exp + 65 s).
short="$(ct_mint short)"
forged="$(python3 -c 'import sys
h, p, sig = sys.argv[1].split(".")
i = len(sig) // 2
print(".".join([h, p, sig[:i] + ("A" if sig[i] != "A" else "B") + sig[i + 1:]]))' "$short" 2>/dev/null)"
exp="$(python3 -c 'import base64, json, sys
p = sys.argv[1].split(".")[1]; print(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))["exp"])' "$short" 2>/dev/null)"
fresh="$(jchat "$short")"; bent="$(jchat "$forged")"
if [[ "$fresh" != 200 || -z "$exp" ]]; then
  echo "SKIP an altered or expired token gets 401 (control: the fresh 10 s token got '$fresh')"
else
  if [[ "$bent" == 401 ]]; then ok "listener http: a token with an altered signature -> 401 (unaltered: 200)"
  else bad "listener http: a token with an altered signature -> 401: got '$bent'"; fi
  if ! smoke_full; then echo "SKIP an expired token gets 401 (waits 75 s; nightly: SMOKE_FULL=1)"
  else
    wait_s=$((exp + 65 - $(date +%s))); ((wait_s > 0)) && sleep "$wait_s"
    old="$(jchat "$short")"
    if [[ "$old" == 401 ]]; then ok "listener http: the 10 s token, expired past the 60 s leeway -> 401 (fresh: 200)"
    else bad "listener http: an expired token -> 401: got '$old'"; fi
  fi
fi

# Each alias answers 200 with content. e2e: the mock names the concrete model that served it.
fast_ok=0
while read -r alias target; do
  out="$(chat "$alias")"; c="$(content "$out")"
  if [[ "$(code "$out")" != 200 || -z "$c" ]]; then bad "model $alias returns 200 with content: $(code "$out") $(brief "$out")"
  elif [[ "${LAB_ENV:-}" == e2e && "$c" != "mock $target" ]]; then bad "model $alias is served by $target: got '$c'"
  else ok "model $alias returns 200 with content ('$c')"; [[ $alias == fast ]] && fast_ok=1; fi
done <<<"$ALIASES"

# Concrete model IDs and unknown names are rejected. Control: alias fast works.
for m in openai/gpt-oss-20b gemini-3.6-flash no-such-model; do
  if ((fast_ok == 0)); then echo "SKIP model $m is rejected (control: fast failed)"; continue; fi
  out="$(chat "$m")"
  if [[ "$(code "$out")" == 4?? ]]; then ok "model $m is rejected with $(code "$out")"
  else bad "model $m is rejected: $(code "$out") $(brief "$out")"; fi
done

# Only labelled clients reach the proxy. Control: the labelled client got 200.
# smoke-none has no egress at all (default-deny); in e2e, smoke-egress-ctl may send to the proxy
# (e2e policy), so its CLOSED proves the proxy's own ingress rule is selective.
if ((fast_ok == 0)); then echo "SKIP an unlabelled platform pod can't connect to the proxy (control: labelled client failed)"
elif [[ "$(tcp $P smoke-none lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "an unlabelled platform pod can't connect to the proxy (a labelled one gets 200)"
else bad "an unlabelled platform pod can't connect to the proxy: it connected"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP proxy ingress rejects unlabelled pods whose egress allows it (e2e helper policy)"
elif ((fast_ok == 0)); then echo "SKIP proxy ingress rejects unlabelled pods whose egress allows it (control failed)"
elif [[ "$(tcp $P smoke-egress-ctl lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "proxy ingress rejects unlabelled pods whose egress allows it"
else bad "proxy ingress rejects unlabelled pods whose egress allows it: it connected"; fi

# Only the proxy reaches public 443, and never private IPs.
pub="$(tcp $P smoke-proxy 1.1.1.1 443)"
if [[ "$pub" == OPEN ]]; then ok "a proxy-labelled pod reaches public 1.1.1.1:443"
elif strict; then bad "a proxy-labelled pod reaches public 1.1.1.1:443: $pub"
else echo "SKIP a proxy-labelled pod reaches public 1.1.1.1:443 (no direct internet here: $pub)"; fi
if [[ "$pub" != OPEN ]]; then echo "SKIP an unlabelled platform pod can't reach 1.1.1.1:443 (control above failed)"
elif [[ "$(tcp $P smoke-none 1.1.1.1 443)" == CLOSED ]]; then ok "an unlabelled platform pod can't reach 1.1.1.1:443"
else bad "an unlabelled platform pod can't reach 1.1.1.1:443: it connected"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP a proxy-labelled pod can't reach a private pod IP on 443 (e2e helper policies)"
else
  tip="$(k -n $P get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  if [[ -z "$tip" || "$(tcp $P smoke-egress-ctl "$tip" 443)" != OPEN ]]; then
    echo "SKIP a proxy-labelled pod can't reach a private pod IP on 443 (control: target ${tip:-without IP} not reachable)"
  elif [[ "$(tcp $P smoke-proxy "$tip" 443)" == CLOSED ]]; then
    ok "a proxy-labelled pod can't reach a private pod IP on 443 ($tip; the control pod can)"
  else bad "a proxy-labelled pod can't reach a private pod IP on 443: reached $tip"; fi
fi

if [[ "${LAB_ENV:-}" == e2e ]]; then
  log="$(k -n $P logs deployment/llm-mock --tail=200 2>&1)"
  if grep -q 'POST /gemini-flash/v1beta/models/gemini-3.6-flash:generateContent HTTP/1.1" 200' <<<"$log" &&
    grep -q 'POST /groq-gpt-oss-20b/chat/completions HTTP/1.1" 200' <<<"$log"; then
    ok "the mock served Gemini (generateContent) and Groq (chat/completions) requests"
  else bad "the mock served Gemini and Groq requests: $(tail -3 <<<"$log" | tr '\n' ' ')"; fi
fi

# ---------------------------------------------------------------- loopback NodePort

# From the node, 127.0.0.1:30080 answers model fast with 200.
lo_ok=0
out="$(chat fast $SMOKE_NODE_NS/smoke-node http://127.0.0.1:30080)"; c="$(content "$out")"
if [[ "$(code "$out")" == 200 && -n "$c" ]]; then ok "from the node, 127.0.0.1:30080 model fast returns 200 ('$c')"; lo_ok=1
else bad "from the node, 127.0.0.1:30080 model fast returns 200: $(code "$out") $(brief "$out")"; fi

# Every InternalIP of the node (the VM has an IPv4 and an IPv6 one, both public) refuses
# :30080 (curl exit 7). Control: the loopback request above. curl's stderr goes to its stdout inside the pod, so its
# error text can't interleave with the trailing " rc=N" across the two exec streams.
node_ips="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}' 2>&1)"
if ((lo_ok == 0)); then echo "SKIP the node's InternalIPs refuse :30080 (control: 127.0.0.1:30080 failed)"
elif [[ -z "$node_ips" || ! "$node_ips" =~ ^[0-9a-fA-F.:\ ]+$ ]]; then bad "the node's InternalIPs refuse :30080: no InternalIP ('$node_ips')"
else
  for ip in $node_ips; do
    host="$ip"; [[ "$ip" == *:* ]] && host="[$ip]"
    if [[ "$ip" == 127.* || "$ip" == ::1 ]]; then bad "the node's InternalIP $ip:30080 is refused: InternalIP is loopback"; continue; fi
    out="$(k -n $SMOKE_NODE_NS exec smoke-node -- sh -c "curl -gsS -m 5 -o /dev/null -w '%{http_code}' \
      -H 'content-type: application/json' -d '{\"model\":\"fast\",\"messages\":[{\"role\":\"user\",\"content\":\"ok\"}]}' \
      'http://$host:30080/v1/chat/completions' 2>&1; echo \" rc=\$?\"" 2>&1)"
    if [[ "$out" == *" rc=7" ]]; then ok "the node's InternalIP $host:30080 refuses the connection (127.0.0.1 answers)"
    else bad "the node's InternalIP $host:30080 refuses the connection: $(tr '\n' ' ' <<<"$out")"; fi
  done
fi

# ---------------------------------------------------------------- Gemini tool schemas
# post: POST the JSON on stdin as the gateway client (stdin, not argv: bodies over 128 KB);
# prints the body, then the HTTP status. Retries 429/5xx once (free tiers; e2e never sees them).
post() {
  local body out i; body="$(cat)"
  for i in 1 2; do
    ct_refresh
    out="$(k -n $P exec -i smoke-gw-client -- curl -sS -m "$TIMEOUT" -w '\n%{http_code}' -H "authorization: Bearer $CT_TOKEN" \
      -H 'content-type: application/json' --data-binary @- "$GW/v1/chat/completions" <<<"$body" 2>&1)"
    [[ "$(tail -1 <<<"$out")" =~ ^(429|5..)$ ]] || break
    ((i < 2)) && sleep 10
  done
  printf '%s\n' "$out"
}
# toolreq <model> [<pad bytes> [<tool_call_id> [<tool result>]]]: an OpenCode-style request
# whose tool schema uses exclusiveMinimum/exclusiveMaximum (zod .positive() emits these).
# With an id, it is the second turn: the assistant's tool call plus the tool's result.
toolreq() {
  python3 -c '
import json, sys
model, pad = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0
tool = {"type": "function", "function": {"name": "get_page", "description": "Get page n of the Contoso handbook",
        "parameters": {"type": "object", "required": ["n"], "properties": {"n": {
            "type": "integer", "exclusiveMinimum": 0, "exclusiveMaximum": 100, "description": "page number"}}}}}
msgs = [{"role": "user", "content": "Call get_page for page 2." + (" " + "a" * pad if pad else "")}]
req = {"model": model, "max_tokens": 256, "tools": [tool], "messages": msgs}
if len(sys.argv) > 3:
    msgs += [{"role": "assistant", "content": None, "tool_calls": [{"id": sys.argv[3], "type": "function",
              "function": {"name": "get_page", "arguments": "{\"n\":2}"}}]},
             {"role": "tool", "tool_call_id": sys.argv[3], "content": sys.argv[4]}]
else:
    req["tool_choice"] = "required"
print(json.dumps(req))' "$@"
}
# toolcall <response>: "<id> <function name>" of the first tool call, or empty.
toolcall() { sed '$d' <<<"$1" | python3 -c 'import json, sys
try:
    c = json.load(sys.stdin)["choices"][0]["message"]["tool_calls"][0]; print(c["id"], c["function"]["name"])
except Exception: print("")'; }
GEMINI_400='POST /gemini-flash/v1beta/models/gemini-3.6-flash:generateContent HTTP/1.1" 400'
m400() { k -n $P logs deployment/llm-mock --tail=-1 2>/dev/null | grep -c "$GEMINI_400"; }

# Control (e2e): the mock rejects exclusiveMinimum like the Gemini API, and accepts the rest.
mock_ok=1
if [[ "${LAB_ENV:-}" == e2e ]]; then
  # shellcheck disable=SC2016 # $1 expands in the mock pod's sh
  gem='wget -q -O /dev/null --header "x-goog-api-key: fake" --header "content-type: application/json" --post-data "$1" http://127.0.0.1:8080/gemini-flash/v1beta/models/gemini-3.6-flash:generateContent 2>&1; echo rc=$?'
  decl='{"contents":[{"role":"user","parts":[{"text":"hi"}]}],"tools":[{"functionDeclarations":[{"name":"get_page","parameters":{"type":"object","properties":{"n":{"type":"integer"MIN}}}}]}]}'
  with="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "${decl/MIN/,\"exclusiveMinimum\":0}" 2>&1 | tail -1)"
  without="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "${decl/MIN/}" 2>&1 | tail -1)"
  if [[ "$with" == rc=1 && "$without" == rc=0 ]]; then ok "control: the e2e Gemini mock rejects exclusiveMinimum (400) and accepts the same tool without it"
  else bad "control: the mock rejects exclusiveMinimum: with '$with', without '$without'"; mock_ok=0; fi
fi
# Coder (Gemini first) answers a tool request with a tool call.
before400=$(m400)
out1="$(toolreq coder | post)"; tc="$(toolcall "$out1")"; id1="${tc% *}"
if [[ "$(code "$out1")" == 200 && "${tc#* }" == get_page ]]; then
  if [[ "${LAB_ENV:-}" == e2e && "$id1" != *__thought__mock-sig-gemini-flash ]]; then
    bad "coder tool call carries gemini-flash's thought signature in its id: got id '$id1'"
  else ok "coder with an exclusiveMinimum/exclusiveMaximum tool returns 200 and a get_page tool call"; fi
else bad "coder with an exclusiveMinimum/exclusiveMaximum tool returns a tool call: $(code "$out1") $(brief "$out1")"; fi
# Only the native Gemini provider puts __thought__ into the id: without it, a fallback (OpenRouter)
# served the call and the workaround wasn't exercised in this run.
if [[ "${LAB_ENV:-}" != e2e && -n "$id1" ]]; then
  if [[ "$id1" == *__thought__* ]]; then ok "the tool call came from Gemini (thought signature in the id)"
  else echo "SKIP served by Gemini: a fallback tier answered (no __thought__ in the id), workaround not exercised"; fi
fi
if [[ "${LAB_ENV:-}" == e2e ]]; then
  if ((mock_ok == 0)); then echo "SKIP the fields never reached Gemini (control failed)"
  elif (($(m400) == before400)); then ok "the fields never reached the Gemini mock (no new 400)"
  else bad "the fields never reached the Gemini mock: it answered 400"; fi
fi
# The second turn echoes the tool call id (the gateway keeps the thought signature in it).
if [[ -z "$id1" ]]; then echo "SKIP second tool turn returns 200 (the first turn returned no tool call)"
else
  out2="$(toolreq coder 0 "$id1" 'Page 2: holidays are in August.' | post)"; c2="$(content "$out2")"
  # A real model may answer the second turn with another tool call instead of text: also fine.
  [[ -z "$c2" && "${LAB_ENV:-}" != e2e ]] && c2="$(toolcall "$out2" | sed 's/^.* /tool call /')"
  if [[ "$(code "$out2")" != 200 || -z "$c2" ]]; then bad "second tool turn returns 200: $(code "$out2") $(brief "$out2")"
  elif [[ "${LAB_ENV:-}" == e2e && "$c2" != "mock gemini-flash tool result ok" ]]; then bad "second tool turn reached gemini-flash with the signature: got '$c2'"
  else ok "second tool turn (id echoed back) returns 200 ('$c2')"; fi
  if [[ "${LAB_ENV:-}" == e2e ]]; then # control: without the signature in the id, Gemini says 400
    outc="$(toolreq coder 0 "${id1%%__thought__*}" 'Page 2: holidays are in August.' | post)"
    if [[ "$(code "$outc")" == 400 ]] && grep -q thought_signature <<<"$outc"; then
      ok "control: the same turn with the signature cut from the id gets 400 thought_signature"
    else bad "control: the turn without the signature gets 400: $(code "$outc") $(brief "$outc")"; fi
  fi
fi
# (e2e): other providers get the tools unchanged; message text is never touched.
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP Groq gets tools unchanged, message text untouched (e2e; the alias checks are the VM control)"
else
  c="$(content "$(toolreq fast | post)")"
  if [[ "$c" == "mock groq-gpt-oss-20b saw exclusiveMinimum" ]]; then ok "fast (Groq) still receives exclusiveMinimum"
  else bad "fast (Groq) still receives exclusiveMinimum: got '$c'"; fi
  c="$(content "$(post <<<'{"model":"coder","messages":[{"role":"user","content":"What does \"exclusiveMinimum\":0 mean in JSON Schema?"}]}')")"
  if [[ "$c" == "mock gemini-flash saw literal" ]]; then ok "coder message text containing \"exclusiveMinimum\":0 reaches Gemini unchanged"
  else bad "coder message text reaches Gemini unchanged: got '$c'"; fi
fi
# (e2e): a 150 KB request (a large OpenCode prompt) with the tool still works.
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP a 150 KB tool request works (e2e; VM call budget)"
else
  outb="$(toolreq coder 150000 | post)"
  if [[ "$(code "$outb")" == 200 && "$(toolcall "$outb")" == *get_page ]]; then ok "a 150 KB coder tool request returns a tool call (limit 2 MiB)"
  else bad "a 150 KB coder tool request returns a tool call: $(code "$outb") $(brief "$outb")"; fi
fi

# ---------------------------------------------------------------- Groq reasoning_content
# turn2 <model> [tool]: a second turn whose assistant message carries the reasoning_content the
# gateway handed OpenCode on the first turn (with "tool": a tool call plus its result too).
turn2() {
  python3 -c '
import json, sys
a = {"role": "assistant", "content": "Hello there", "reasoning_content": "The user greets me; reply briefly."}
msgs = [{"role": "user", "content": "hi"}, a]
if len(sys.argv) > 2:
    a["content"] = ""
    a["tool_calls"] = [{"id": "call_1", "type": "function", "function": {"name": "get_page", "arguments": "{\"n\":2}"}}]
    msgs.append({"role": "tool", "tool_call_id": "call_1", "content": "Page 2: holidays are in August."})
msgs.append({"role": "user", "content": "Reply with one word: ok"})
print(json.dumps({"model": sys.argv[1], "max_tokens": 1024, "messages": msgs}))' "$@"
}
# Control (e2e): the mock rejects reasoning_content on a Groq path like Groq, accepts it without.
if [[ "${LAB_ENV:-}" == e2e ]]; then
  # shellcheck disable=SC2016 # $1 expands in the mock pod's sh
  grq='wget -q -O /dev/null --header "authorization: Bearer fake" --header "content-type: application/json" --post-data "$1" http://127.0.0.1:8080/groq-gpt-oss-20b/chat/completions 2>&1; echo rc=$?'
  hist='{"model":"x","messages":[{"role":"user","content":"hi"},{"role":"assistant","content":"Hello"RC},{"role":"user","content":"ok"}]}'
  with="$(k -n $P exec deploy/llm-mock -- sh -c "$grq" _ "${hist/RC/,\"reasoning_content\":\"r\"}" 2>&1 | tail -1)"
  without="$(k -n $P exec deploy/llm-mock -- sh -c "$grq" _ "${hist/RC/}" 2>&1 | tail -1)"
  if [[ "$with" == rc=1 && "$without" == rc=0 ]]; then ok "control: the e2e Groq mock rejects reasoning_content (400) and accepts the same turn without it"
  else bad "control: the Groq mock rejects reasoning_content: with '$with', without '$without'"; fi
fi
# Second turns on fast (and judge in e2e) return 200, with content and tool calls kept.
for alias in fast judge; do
  if [[ "${LAB_ENV:-}" != e2e && "$alias" == judge ]]; then echo "SKIP judge second turn (VM call budget: fast covers the Groq path)"; continue; fi
  out="$(turn2 "$alias" | post)"; c="$(content "$out")"
  if [[ "$(code "$out")" != 200 || -z "$c" ]]; then bad "$alias second turn with reasoning_content returns 200: $(code "$out") $(brief "$out")"
  elif [[ "${LAB_ENV:-}" == e2e && "$c" != *"(assistant said: Hello there, tool_calls: 0)" ]]; then bad "$alias history reaches Groq intact: got '$c'"
  else ok "$alias second turn with reasoning_content returns 200 ('$c')"; fi
done
if [[ "${LAB_ENV:-}" == e2e ]]; then
  c="$(content "$(turn2 fast tool | post)")"
  if [[ "$c" == "mock groq-gpt-oss-20b (assistant said: , tool_calls: 1)" ]]; then ok "a tool-call turn with reasoning_content keeps its tool call (only reasoning_content dropped)"
  else bad "a tool-call turn with reasoning_content keeps its tool call: got '$c'"; fi
fi

# ---------------------------------------------------------------- trailing assistant message
# OpenCode 1.19.5 ends the last step's request with an assistant message (MAX_STEPS_PROMPT,
# packages/opencode/src/session/prompt.ts); Gemini rejects a conversation ending on the model's side.
MAXSTEPS='CRITICAL - MAXIMUM STEPS REACHED. Respond with text only.'
# laststep <model>: a user turn, then the assistant's max-steps message last.
laststep() { printf '{"model":"%s","max_tokens":1024,"messages":[{"role":"user","content":"Find the holiday policy."},{"role":"assistant","content":"%s"}]}' "$1" "$MAXSTEPS"; }
# Control (e2e): the Gemini mock rejects contents ending with a model turn, accepts it ending with user.
if [[ "${LAB_ENV:-}" == e2e ]]; then
  # shellcheck disable=SC2016 # $1 expands in the mock pod's sh
  gem='wget -q -O /dev/null --header "x-goog-api-key: fake" --header "content-type: application/json" --post-data "$1" http://127.0.0.1:8080/gemini-flash/v1beta/models/gemini-3.6-flash:generateContent 2>&1; echo rc=$?'
  turns='{"contents":[{"role":"user","parts":[{"text":"hi"}]},{"role":"ROLE","parts":[{"text":"max steps"}]}]}'
  with="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "${turns/ROLE/model}" 2>&1 | tail -1)"
  without="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "${turns/ROLE/user}" 2>&1 | tail -1)"
  if [[ "$with" == rc=1 && "$without" == rc=0 ]]; then ok "control: the e2e Gemini mock rejects contents ending with a model turn (400) and accepts it ending with user"
  else bad "control: the Gemini mock rejects a trailing model turn: with '$with', without '$without'"; fi
fi
# Coder answers a request ending with an assistant message; in e2e the reply shows the
# max-steps text reached gemini-flash as the last (user) turn.
out="$(laststep coder | post)"; c="$(content "$out")"
if [[ "$(code "$out")" != 200 || -z "$c" ]]; then bad "coder request ending with an assistant message returns 200: $(code "$out") $(brief "$out")"
elif [[ "${LAB_ENV:-}" == e2e && "$c" != "mock gemini-flash (last user turn: CRITICAL - MAXIMUM STEPS REACHED)" ]]; then bad "the max-steps text reaches gemini-flash as the last user turn: got '$c'"
else ok "coder request ending with an assistant message returns 200 ('$c')"; fi
# (e2e): Groq still gets the trailing assistant message as assistant (fast/judge unchanged).
if [[ "${LAB_ENV:-}" == e2e ]]; then
  c="$(content "$(laststep fast | post)")"
  # content() keeps 80 characters: enough to show the message arrived as the assistant's.
  if [[ "$c" == "mock groq-gpt-oss-20b (assistant said: CRITICAL - MAXIMUM STEPS REACHED."* ]]; then ok "fast (Groq) still receives the trailing message as assistant"
  else bad "fast (Groq) still receives the trailing message as assistant: got '$c'"; fi
fi

# ---------------------------------------------------------------- failover
# (e2e): flip coder's priority-0 mock to "always 429" (with Retry-After: 1).
mock() { k -n $P exec deploy/llm-mock -- sh -c "$1" >/dev/null 2>&1; }
mocklog() { k -n $P logs deployment/llm-mock --tail=-1 2>/dev/null | grep -c "$1"; }
P0='POST /gemini-flash/v1beta/models/gemini-3.6-flash:generateContent HTTP/1.1"'
P1='POST /gemini-flash-lite/v1beta/models/gemini-3.5-flash-lite:generateContent HTTP/1.1"'
if [[ "${LAB_ENV:-}" != e2e ]]; then
  echo "SKIP coder fails over to gemini-flash-lite and back (e2e: needs the switchable mock)"
  echo "SKIP the first request that hits a 429 still returns 200 (e2e)"
elif ! smoke_full; then echo "SKIP failover, eviction and tools on the failover tier (waits ~40 s; nightly: SMOKE_FULL=1)"
else
  out="$(CHAT_TRIES=1 chat coder)"
  if [[ "$(code "$out")" != 200 || "$(content "$out")" != "mock gemini-flash" ]]; then
    echo "SKIP failover checks (control: coder isn't served by gemini-flash before the 429: $(code "$out") $(content "$out"))"
  else
    p0_429=$(mocklog "$P0 429"); p1_200=$(mocklog "$P1 200")
    mock 'touch /tmp/429-gemini-flash'; t0=$SECONDS
    first="" n200=0
    for i in $(seq 1 10); do
      out="$(CHAT_TRIES=1 chat coder)"; [[ -z "$first" ]] && first="$(code "$out") $(content "$out")"
      [[ "$(code "$out")" == 200 && "$(content "$out")" == "mock gemini-flash-lite" ]] && n200=$((n200 + 1))
    done
    d429=$(($(mocklog "$P0 429") - p0_429)); d200=$(($(mocklog "$P1 200") - p1_200))
    if ((n200 == 10 && d429 >= 1 && d200 >= 10)); then
      ok "with gemini-flash at 429, 10/10 coder requests return 200 from gemini-flash-lite (mock: $d429 x 429 on p0, $d200 x 200 on p1)"
    else bad "10 coder requests fail over: $n200/10 from gemini-flash-lite, mock $d429 x 429 on p0, $d200 x 200 on p1"; fi
    if ((d429 < 1)); then echo "SKIP first request after the 429 returns 200 (control: the mock never returned 429)"
    elif [[ "$first" == "200 mock gemini-flash-lite" ]]; then ok "the first request that hit the 429 still returned 200 (retried on the next priority)"
    else bad "the first request that hit the 429 returns 200: got '$first'"; fi
    # Back to priority 0 once the eviction (30 s) ends; Retry-After: 1 must not end it early.
    mock 'rm -f /tmp/429-gemini-flash'; back=""
    while ((SECONDS - t0 < 80)); do
      out="$(CHAT_TRIES=1 chat coder)"
      [[ "$(content "$out")" == "mock gemini-flash" ]] && { back=$((SECONDS - t0)); break; }
      sleep 3
    done
    if ((d429 < 1)); then
      echo "SKIP coder returns to gemini-flash after the eviction (control: the mock never returned 429)"
      echo "SKIP Retry-After doesn't shorten the eviction (control: no eviction happened)"
    elif [[ -z "$back" ]]; then bad "coder returns to gemini-flash after the eviction: still not after 80 s"
    else ok "coder is back on gemini-flash ${back}s after the first 429"; fi
    # On the failover tier: with gemini-flash out, the tool request lands on gemini-flash-lite,
    # whose own transformation strips the fields too.
    mock 'touch /tmp/429-gemini-flash'
    outf="$(toolreq coder | post)"; tcf="$(toolcall "$outf")"
    mock 'rm -f /tmp/429-gemini-flash'
    if [[ "$(code "$outf")" == 200 && "$tcf" == *__thought__mock-sig-gemini-flash-lite\ get_page ]]; then
      ok "with gemini-flash at 429, the tool request is served by gemini-flash-lite (fields stripped there too)"
    else bad "tool request on the failover tier gemini-flash-lite: $(code "$outf") '$tcf' $(brief "$outf")"; fi
  fi
fi

# The proxy's access log names the alias, the provider and the provider model per request
# (fields agw.ai.original_model, gen_ai.provider.name, gen_ai.request.model).
plog="$(k -n $P logs deployment/lab-gateway --since=15m 2>&1)"
for a in coder fast judge; do
  line="$(grep -F "$a" <<<"$plog" | grep 'gen_ai.provider.name' | grep 'gen_ai.request.model' | grep -E "original_model[\"=: ]+\"?$a\b" | tail -1)"
  if [[ -n "$line" ]]; then
    ok "access log for $a: $(grep -oE 'gen_ai\.(provider\.name|request\.model)[=:" ]+[^ ,"]+' <<<"$line" | tr '\n' ' ')"
  else bad "access log names alias $a, its provider and model: no matching line in the last 15 min"; fi
done

# ---------------------------------------------------------------- hang -> timeout -> failover
# A backend timeout on the listener turns a hung provider into a retryable 504 that evicts it
# (v1.7.0 has no timeout on AgentgatewayModel). 30 s + 0.5 s backoff + the next tier < 60 s.
if [[ "${LAB_ENV:-}" != e2e ]]; then
  echo "SKIP coder fails over when gemini-flash hangs (e2e: needs the switchable mock; the alias checks cover the VM)"
elif ! smoke_full; then echo "SKIP coder fails over when gemini-flash hangs (waits for the 30 s timeout; nightly: SMOKE_FULL=1)"
else
  # Control: coder is back on gemini-flash (the 429s above evict it for >= 30 s).
  t0=$SECONDS out=""
  while ((SECONDS - t0 < 100)); do
    out="$(CHAT_TRIES=1 chat coder)"
    [[ "$(content "$out")" == "mock gemini-flash" ]] && break
    sleep 3
  done
  if [[ "$(content "$out")" != "mock gemini-flash" ]]; then
    # The mock is always there in e2e, so a failed control is a failure, not a SKIP that hides the failover check.
    bad "coder fails over when gemini-flash hangs: control failed, coder not back on gemini-flash after 100 s: $(code "$out") '$(content "$out")'"
  else
    mock 'touch /tmp/hang-gemini-flash'
    t1=$SECONDS; out="$(TIMEOUT=60 CHAT_TRIES=1 chat coder)"; secs=$((SECONDS - t1))
    # Evicted: the next request goes straight to gemini-flash-lite, well inside the e2e 10 s.
    t2=$SECONDS; out2="$(CHAT_TRIES=1 chat coder)"; secs2=$((SECONDS - t2))
    mock 'rm -f /tmp/hang-gemini-flash'
    if [[ "$(code "$out")" == 200 && "$(content "$out")" == "mock gemini-flash-lite" ]] && ((secs < 60)); then
      ok "with gemini-flash hanging, coder returns 200 from gemini-flash-lite in ${secs}s"
    else bad "with gemini-flash hanging, coder returns 200 from gemini-flash-lite within 60 s: $(code "$out") '$(content "$out")' after ${secs}s $(brief "$out")"; fi
    if [[ "$(code "$out2")" == 200 && "$(content "$out2")" == "mock gemini-flash-lite" ]] && ((secs2 < 10)); then
      ok "the hung gemini-flash is evicted: the next coder request is served by gemini-flash-lite in ${secs2}s"
    else bad "the hung gemini-flash is evicted, next coder request served by gemini-flash-lite at once: $(code "$out2") '$(content "$out2")' after ${secs2}s"; fi
  fi
fi

# ---------------------------------------------------------------- traces
# Every request on lab-gateway is traced to the OTel collector (platform/observability), metadata
# only (ADR 0014). e2e reads each trace back from the Jaeger stand-in by its trace ID; the VM
# checks the collector's exporter counters after one real `fast` request.
O=observability
OTEL_SEL=app.kubernetes.io/name=opentelemetry-collector,app.kubernetes.io/instance=otel-collector
EXPORTER=otlp_http/grafana
hex() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }
# tchat <alias> <trace id> <span id> <prompt>: one request as the gateway client with a sampled
# traceparent; prints the body, then the HTTP status. An empty trace ID sends no traceparent.
tchat() {
  local body tp=(); body="$(python3 -c 'import json, sys; print(json.dumps({"model": sys.argv[1], "max_tokens": 64,
    "messages": [{"role": "user", "content": sys.argv[2]}]}))' "$1" "$4")"
  [[ -n "$2" ]] && tp=(-H "traceparent: 00-$2-$3-01")
  ct_refresh
  k -n $P exec smoke-gw-client -- curl -sS -m "$TIMEOUT" -w '\n%{http_code}' -H 'content-type: application/json' -H "authorization: Bearer $CT_TOKEN" \
    "${tp[@]}" -d "$body" "$GW/v1/chat/completions" 2>&1
}
# jtrace <trace id> [<tries>]: the trace from the Jaeger stand-in once it holds the LLM span (the
# proxy batches spans for ~5 s), else the last answer.
jtrace() {
  local out="" i
  for ((i = 0; i < ${2:-20}; i++)); do
    out="$(k get --raw "/api/v1/namespaces/$O/services/http:jaeger:16686/proxy/api/traces/$1" 2>/dev/null)"
    grep -q '"gen_ai.request.model"' <<<"$out" && break
    sleep 3
  done
  printf '%s' "$out"
}
# llmspan <trace JSON> <parent span id>: the server span that carries gen_ai.request.model, as
# "<service> <parent ok> <alias> <provider> <provider model> <in> <out> <µs>", then the statuses of
# its client (upstream attempt) spans; or "none: <reason>".
llmspan() { python3 -c '
import json, sys
try: t = json.loads(sys.argv[1])["data"][0]
except Exception as e: print("none: no trace:", str(e)[:80]); sys.exit()
tags = lambda s: {x["key"]: x["value"] for x in s.get("tags", [])}
llm = [s for s in t["spans"] if "gen_ai.request.model" in tags(s)]
if len(llm) != 1: print("none:", len(llm), "spans with gen_ai.request.model in", len(t["spans"])); sys.exit()
s = llm[0]; g = tags(s)
parent = any(r.get("refType") == "CHILD_OF" and r.get("spanID") == sys.argv[2] for r in s.get("references", []))
print(t["processes"][s["processID"]]["serviceName"], "parent=" + str(parent).lower(), *(g.get(k, "-") for k in (
    "agw.ai.original_model", "gen_ai.provider.name", "gen_ai.request.model", "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens")), s.get("duration", 0))
kids = [tags(c).get("http.status", "?") for c in t["spans"]
        if any(r.get("spanID") == s["spanID"] for r in c.get("references", []))]
print("attempts", *kids)' "$1" "$2"; }
# The provider model of the concrete model named in the mock's reply ("mock <name>").
provider_model() { awk -v n="${1#mock }" '$1 == n {print $4}' <<<"$CONCRETE"; }

# The proxy reaches the collector on 4317, not 4318 (that is for lab.ai/otel-client pods).
otel4317="$(tcp $P smoke-proxy otel-collector.$O.svc 4317)"
if [[ "$otel4317" == OPEN ]]; then ok "a proxy-labelled pod reaches the collector on 4317"
else bad "a proxy-labelled pod reaches the collector on 4317: $otel4317"; fi
if [[ "$otel4317" != OPEN ]]; then echo "SKIP the proxy can't reach the collector on 4318 (control: 4317 failed)"
elif [[ "$(tcp $P smoke-proxy otel-collector.$O.svc 4318)" == CLOSED ]]; then ok "the proxy can't reach the collector on 4318 (4317 only)"
else bad "the proxy can't reach the collector on 4318: it connected"; fi

# (VM and e2e): one `fast` request without traceparent (randomSampling) -> the collector's
# exporter sends spans and fails none. Self-metrics through the API server's pod proxy.
otelpod="$(k -n $O get pods -l "$OTEL_SEL" --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
metric() {
  k get --raw "/api/v1/namespaces/$O/pods/http:$otelpod:8888/proxy/metrics" 2>/dev/null |
    awk -v m="$1" -v e="exporter=\"$EXPORTER\"" 'index($0, m "{") == 1 && index($0, e) {s += $NF} END {print s + 0}'
}
if ! smoke_full; then echo "SKIP a fast request raises $EXPORTER sent spans (waits for the counters; reads the trace back; nightly: SMOKE_FULL=1)"
else
  # Baseline once the counter is steady: spans of earlier smoke requests sit in the proxy's ~5 s batch.
  sent0="$(metric otelcol_exporter_sent_spans)"
  for _ in $(seq 1 10); do
    sleep 4; cur="$(metric otelcol_exporter_sent_spans)"; [[ "$cur" == "$sent0" ]] && break; sent0="$cur"
  done
  failed0="$(metric otelcol_exporter_send_failed_spans)"
  out="$(tchat fast "" "" "Reply with one word: ok")"
  sent="$sent0" failed="$failed0"
  if [[ "$(code "$out")" == 200 ]]; then
    for _ in $(seq 1 20); do
      sent="$(metric otelcol_exporter_sent_spans)" failed="$(metric otelcol_exporter_send_failed_spans)"
      [[ "$sent" -gt "$sent0" || "$failed" -gt "$failed0" ]] && break
      sleep 3
    done
  fi
  if [[ "$(code "$out")" != 200 ]] && ! strict; then echo "SKIP a fast request raises $EXPORTER sent spans (request failed: $(code "$out"))"
  elif [[ "$(code "$out")" == 200 && "$sent" -gt "$sent0" && "$failed" == "$failed0" ]]; then
    ok "after one fast request, $EXPORTER sent spans $sent0 -> $sent, send_failed stays $failed"
  else bad "after one fast request ($(code "$out")), $EXPORTER sent spans rise and send_failed doesn't: sent $sent0 -> $sent, failed $failed0 -> $failed"; fi
fi

if [[ "${LAB_ENV:-}" != e2e ]]; then
  for a in "a missing ReferenceGrant stops the traces" "the trace has the LLM span" "no prompt or reply text in the trace" "a failed-over request's span names the model that served it"; do
    echo "SKIP ${a%% *} ${a#* } (e2e: reads the Jaeger stand-in; the VM checks the exporter counters)"
  done
else
  # Coder with our traceparent; the trace has one LLM span with alias, provider model,
  # tokens (the mock's usage: 3 in, 2 out) and a duration. The failover checks may have evicted gemini-flash, so
  # the expected provider model comes from the reply.
  TID="$(hex 16)" SID="$(hex 8)" CANARY="canary-$(hex 16)"
  out="$(tchat coder "$TID" "$SID" "Contoso smoke $CANARY: reply with one word")"
  reply="$(content "$out")"; pm="$(provider_model "$reply")"
  trace="$(jtrace "$TID")"; span="$(llmspan "$trace" "$SID")"
  read -r svc parent alias prov model tin tout dur <<<"$(head -1 <<<"$span")"
  ac3=0
  if [[ "$(code "$out")" != 200 || -z "$pm" ]]; then bad "coder request with a traceparent: $(code "$out") '$reply'"
  elif [[ "$svc $parent $alias $prov $model $tin $tout" == "lab-gateway parent=true coder gcp.gemini $pm 3 2" ]] && ((dur > 0)); then
    ok "trace $TID: service lab-gateway, agw.ai.original_model=coder, gen_ai.request.model=$pm, tokens in 3 / out 2, ${dur} µs"; ac3=1
  else bad "trace $TID has the LLM span (want lab-gateway parent=true coder gcp.gemini $pm 3 2 >0): '$(head -1 <<<"$span")'"; fi

  # Neither the canary, nor the reply text, nor the fake provider key is anywhere in that
  # trace (span tags, events, process). Control: found the trace in this run.
  if ((ac3 == 0)); then echo "SKIP no prompt or reply text in the trace (control: found no trace)"
  else
    leaks=""
    for s in "$CANARY" "$reply" AIza-fake-e2e; do grep -qF -- "$s" <<<"$trace" && leaks+=" '$s'"; done
    if [[ -z "$leaks" ]]; then ok "the trace holds neither the prompt's canary, the reply text '$reply' nor the provider key"
    else bad "the trace contains:$leaks"; fi
    # The model span says who called by the token's sub (the rovo-mcp smoke checks the MCP span).
    ct_refresh
    sub="$(python3 -c 'import base64, json, sys
p = sys.argv[1].split(".")[1]; print(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))).get("sub", ""))' "$CT_TOKEN" 2>/dev/null)"
    who="$(python3 -c 'import json, sys
t = json.loads(sys.argv[1])["data"][0]; tags = lambda s: {x["key"]: x["value"] for x in s.get("tags", [])}
print(*[tags(s).get("enduser.pseudo.id", "-") for s in t["spans"] if "gen_ai.request.model" in tags(s)])' "$trace" 2>/dev/null)"
    if [[ -n "$sub" && "$who" == "$sub" ]]; then ok "the model span carries enduser.pseudo.id = the token's sub"
    else bad "the model span carries enduser.pseudo.id = the token's sub: got '$who'"; fi
  fi

  # Fast with groq-gpt-oss-20b at 429 fails over to groq-qwen-27b; the LLM span names the
  # model that served it, and its upstream attempts are 429 then 200. (fast, not coder:
  # already took gemini-flash out of service for 30 s.)
  out="$(CHAT_TRIES=1 chat fast)"
  if [[ "$(content "$out")" != "mock groq-gpt-oss-20b" ]]; then
    echo "SKIP a failed-over request's span names the model that served it (control: fast isn't on groq-gpt-oss-20b: $(code "$out") '$(content "$out")')"
  else
    mock 'touch /tmp/429-groq-gpt-oss-20b'
    TID="$(hex 16)" SID="$(hex 8)"
    out="$(tchat fast "$TID" "$SID" "Reply with one word: ok")"
    mock 'rm -f /tmp/429-groq-gpt-oss-20b'
    span="$(llmspan "$(jtrace "$TID")" "$SID")"
    if [[ "$(code "$out") $(content "$out")" == "200 mock groq-qwen-27b" && "$(head -1 <<<"$span")" == "lab-gateway parent=true fast groq qwen/qwen3.8-27b "* \
      && "$(tail -1 <<<"$span")" == "attempts 429 200" ]]; then
      ok "trace $TID: fast failed over, gen_ai.request.model=qwen/qwen3.8-27b, upstream attempts 429 then 200"
    else bad "failed-over fast request: $(code "$out") '$(content "$out")', span '$(tr '\n' ' ' <<<"$span")'"; fi
  fi

  # (e2e): the grant is enforced. Without it a traced request leaves no trace; with it back,
  # one does (the control). The policy reports Accepted=True either way (README → Tracing).
  if ((ac3 == 0)); then echo "SKIP a missing ReferenceGrant stops the traces (control: found no trace)"
  else
    k -n $O delete referencegrant agentgateway-tracing --wait >/dev/null 2>&1; sleep 15
    TID="$(hex 16)"; neg="$(code "$(tchat judge "$TID" "$(hex 8)" "Reply with one word: ok")")"
    gone="$(llmspan "$(jtrace "$TID" 5)" x)"
    restore_grant
    back=""
    for _ in $(seq 1 6); do
      TID="$(hex 16)"; tchat judge "$TID" "$(hex 8)" "Reply with one word: ok" >/dev/null
      [[ "$(llmspan "$(jtrace "$TID" 4)" x)" != none:* ]] && { back=1; break; }
    done
    if [[ -z "$back" ]]; then bad "with the ReferenceGrant restored, traces arrive again: none after 6 requests"
    elif [[ "$neg" != 200 ]]; then bad "without the ReferenceGrant a traced request leaves no trace: the request itself failed ($neg)"
    elif [[ "$gone" == none:* ]]; then ok "without the ReferenceGrant a traced request leaves no trace; with it back, traces arrive"
    else bad "without the ReferenceGrant a traced request leaves no trace: got '$gone'"; fi
  fi
fi

# ---------------------------------------------------------------- metrics
# The collector scrapes the proxy's /metrics through Service lab-gateway-metrics:15020 every 30 s
# and exports the points in its metrics pipeline: to Grafana Cloud on the VM, to a debug exporter
# in e2e (values-e2e.yaml; the Jaeger stand-in stores traces only).
MEXP=otlp_http/grafana; [[ "${LAB_ENV:-}" == e2e ]] && MEXP=debug
MSVC=lab-gateway-metrics
gwpod="$(k -n $P get pods -l "$PROXY_SEL,app.kubernetes.io/name=lab-gateway" --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
# The proxy's /metrics and the collector's self-metrics, through the API server's pod proxy.
pmetrics() { k get --raw "/api/v1/namespaces/$P/pods/http:$gwpod:15020/proxy/metrics" 2>/dev/null; }
# selfm <metric> <label text>: sum of the collector's <metric> series whose labels contain the text.
selfm() {
  k get --raw "/api/v1/namespaces/$O/pods/http:$otelpod:8888/proxy/metrics" 2>/dev/null |
    awk -v m="$1" -v f="$2" 'index($0, m "{") == 1 && index($0, f) {s += $NF} END {print s + 0}'
}
# psum <metrics text> <metric> <label text>: sum of the proxy's <metric> series containing the text.
psum() { awk -v m="$2" -v f="$3" 'index($0, m "{") == 1 && index($0, f) {s += $NF} END {print s + 0}' <<<"$1"; }
# tokens_by_model <metrics text>: "<gen_ai_request_model> <token usage count>" per provider model.
tokens_by_model() {
  grep '^agentgateway_gen_ai_client_token_usage_count{' <<<"$1" |
    sed -E 's/.*gen_ai_request_model="([^"]*)".* ([0-9.e+]+)$/\1 \2/' | awk '{s[$1] += $2} END {for (m in s) print m, s[m]}' | LC_ALL=C sort
}
cvals=""; secrets_readable $O && cvals="$(helm --kube-context "$KUBE_CONTEXT" -n $O get values otel-collector --all -o json 2>&1)"

# One coder request raises the proxy's request series for backend platform/coder and the
# token-usage series of the provider model that served it; then the collector's next scrape
# raises otelcol_receiver_accepted_metric_points{receiver="prometheus"}.
# Then the metrics exporter's sent counter rises; on the VM its failed counter doesn't.
before="$(pmetrics)"
acc0="$(selfm otelcol_receiver_accepted_metric_points 'receiver="prometheus"')"
sent0="$(selfm otelcol_exporter_sent_metric_points "exporter=\"$MEXP\"")"
failed0="$(selfm otelcol_exporter_send_failed_metric_points "exporter=\"$MEXP\"")"
out="$(chat coder)"
after="$(pmetrics)"
req0="$(psum "$before" agentgateway_requests_total 'backend="platform/coder"')"
req1="$(psum "$after" agentgateway_requests_total 'backend="platform/coder"')"
rose="$(LC_ALL=C join -a2 -e 0 -o 0,1.2,2.2 <(tokens_by_model "$before") <(tokens_by_model "$after") | awk '$3 > $2 {print $1}' | xargs)"
want_model=""; [[ "${LAB_ENV:-}" == e2e ]] && want_model="$(provider_model "$(content "$out")")"
if [[ "$(code "$out")" != 200 ]] && ! strict; then echo "SKIP a coder request shows up in the proxy's metrics (request failed: $(code "$out"))"
elif [[ "$(code "$out")" == 200 ]] && ((req1 > req0)) && [[ -n "$rose" && (-z "$want_model" || " $rose " == *" $want_model "*) ]]; then
  ok "after one coder request: agentgateway_requests_total{backend=\"platform/coder\"} $req0 -> $req1, token usage rose for gen_ai_request_model=$rose"
else bad "a coder request ($(code "$out")) raises requests_total{backend=platform/coder} ($req0 -> $req1) and the token usage of '${want_model:-its model}' (rose: '$rose')"; fi
acc="$acc0"
for _ in $(seq 1 16); do # up to 80 s: the next 30 s scrape, plus the receiver's start-up jitter
  acc="$(selfm otelcol_receiver_accepted_metric_points 'receiver="prometheus"')"
  [[ "$acc" -gt "$acc0" ]] && break
  sleep 5
done
scraped=0
if [[ "$acc" -gt "$acc0" ]]; then ok "the collector's scrape accepted points: otelcol_receiver_accepted_metric_points{receiver=\"prometheus\"} $acc0 -> $acc"; scraped=1
else bad "otelcol_receiver_accepted_metric_points{receiver=\"prometheus\"} rises within 80 s: stays $acc"; fi
sent="$sent0" failed="$failed0"
for _ in $(seq 1 10); do
  sent="$(selfm otelcol_exporter_sent_metric_points "exporter=\"$MEXP\"")"
  failed="$(selfm otelcol_exporter_send_failed_metric_points "exporter=\"$MEXP\"")"
  [[ "$sent" -gt "$sent0" || "$failed" -gt "$failed0" ]] && break
  sleep 3
done
if ((scraped == 0)); then echo "SKIP $MEXP exports the scraped points (control: no scrape accepted)"
elif [[ "$sent" -gt "$sent0" && "$failed" == "$failed0" ]]; then
  ok "$MEXP sent metric points $sent0 -> $sent, send_failed stays $failed"
else bad "$MEXP sent metric points rise and send_failed doesn't: sent $sent0 -> $sent, failed $failed0 -> $failed"; fi

# At most 1000 series from the gateway: the samples on /metrics minus the metric names the
# live drop rules (helm get values) remove. Only `__name__` drop rules are allowed, so this count
# is exactly what the scrape keeps.
got="$(python3 -c '
import json, re, sys
job = json.loads(sys.argv[1])["config"]["receivers"]["prometheus"]["config"]["scrape_configs"][0]
rules = job.get("metric_relabel_configs", [])
other = [r for r in rules if r.get("action") != "drop" or r.get("source_labels") != ["__name__"]]
if other: print("unsupported rule:", other[0]); sys.exit()
drop = [re.compile(r["regex"]) for r in rules]
names = [re.split(r"[{ ]", l, maxsplit=1)[0] for l in sys.stdin.read().splitlines() if l and not l.startswith("#")]
kept = [n for n in names if not any(d.fullmatch(n) for d in drop)]
print(len(kept), len(names), len(rules))' "$cvals" <<<"$after" 2>&1 | tail -1)"
read -r kept raw nrules <<<"$got"
if [[ "$kept" =~ ^[0-9]+$ ]] && ((raw > 0 && kept <= 1000)); then
  ok "$kept series kept from the gateway (<= 1000; $raw on /metrics, $nrules drop rules)"
elif [[ -z "$cvals" ]]; then echo "SKIP series count against the Helm values' drop rules ($SMOKE_NO_HELM)"
else bad "at most 1000 series kept from the gateway: got '$got'"; fi

if ((scraped == 0)); then echo "SKIP an unlabelled platform pod can't reach the metrics port (control: the scrape failed)"
elif [[ "$(tcp $P smoke-none $MSVC.$P.svc 15020)" == CLOSED ]]; then
  ok "an unlabelled platform pod can't reach the metrics port (the collector's scrape works)"
else bad "an unlabelled platform pod can't reach the metrics port: it connected"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP proxy ingress rejects unlabelled pods on 15020 whose egress allows it (e2e helper policy)"
elif ((scraped == 0)); then echo "SKIP proxy ingress rejects unlabelled pods on 15020 whose egress allows it (control: the scrape failed)"
elif [[ "$(tcp $P smoke-egress-ctl $MSVC.$P.svc 15020)" == CLOSED ]]; then
  ok "proxy ingress rejects an unlabelled pod on 15020 whose egress allows it"
else bad "proxy ingress rejects an unlabelled pod on 15020 whose egress allows it: it connected"; fi

# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/agentgateway || fail=1

exit $fail
