#!/usr/bin/env bash
# #10 AC2-AC8: controller + Gateway lab-gateway in platform (AC1 is in platform/agentgateway-crds).
# #50 AC1-AC7: model aliases coder/fast/judge, gateway clients, gateway-only egress, Secrets.
# #51 AC2-AC4: loopback-only NodePort 30080 for the laptop's SSH tunnel, checked from the node.
# #11 AC1-AC6: failover chains, health/eviction, retry. e2e flips the mock to 429 per model.
# #65 AC1-AC5: OpenCode-style tools with exclusiveMinimum work on the Gemini models (2 real
# Gemini calls on the VM). The e2e mock rejects those fields the way the Gemini API does.
# #14 AC1-AC6: traces to the OTel collector, metadata only; e2e reads them from the Jaeger stand-in.
# #67 AC1-AC4: a second turn carrying reasoning_content works on the Groq models (1 real call on
# the VM). The e2e mock rejects reasoning_content on Groq paths the way Groq does.
# #71 AC1-AC5: the collector scrapes the proxy's metrics (Service lab-gateway-metrics:15020).
# #130 AC1-AC3: a request ending with an assistant message (OpenCode's last step) works on Gemini.
# #107 AC1: a provider that hangs is cut by the backend timeout and failed over; e2e flips the mock
# to "hang" per model.
# #22 checks 1-2: listener http admits only valid realm-contoso tokens (Strict JWT); the other
# calls on http carry Marta's token (platform/keycloak/contoso-token.sh).
# Slow, wait-based checks run with SMOKE_FULL=1 only (nightly e2e --all; scripts/lib/smoke.sh).
# The network checks start long-lived probe pods (label smoke=agentgateway) and delete them on exit.
# With LAB_ENV=vm, #50 AC2 calls the real providers (3 small requests per run).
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
# shellcheck disable=SC1091
source ./chart.env
P=platform
CTRL_SEL=app.kubernetes.io/name=agentgateway,app.kubernetes.io/instance=agentgateway
PROXY_SEL=gateway.networking.k8s.io/gateway-name=lab-gateway
CTRL_IMAGE=cr.agentgateway.dev/controller:v1.7.0
PROXY_IMAGE=cr.agentgateway.dev/agentgateway:v1.7.0
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=agentgateway --ignore-not-found --timeout=60s >/dev/null 2>&1
  ct_stop
  [[ "${LAB_ENV:-}" == e2e ]] && k -n platform exec deploy/llm-mock -- sh -c 'rm -f /tmp/429-* /tmp/hang-*' >/dev/null 2>&1
  # #14 AC1 deletes the ReferenceGrant in e2e; put it back even if smoke is interrupted.
  [[ "${LAB_ENV:-}" == e2e ]] && restore_grant
  return 0
}
# Flux owns the grant (#139): ask Kustomization observability to re-apply it, so no lab-* field
# manager is left on it (#138 AC7), and wait until it is back.
restore_grant() {
  k -n flux-system annotate --overwrite kustomization/observability "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1
  for _ in $(seq 1 60); do k -n observability get referencegrant agentgateway-tracing >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run
cond() { k "$@" -o jsonpath='{range .status.conditions[*]}{.type}={.status} {end}' 2>&1; }

# AC2
got="$(cond get gatewayclass agentgateway)"
if [[ " $got" == *" Accepted=True "* ]]; then ok "#10 AC2 GatewayClass agentgateway is Accepted=True"
else bad "#10 AC2 GatewayClass agentgateway is Accepted=True: $got"; fi

# AC3: Programmed alone is not enough (it was seen True while the proxy crash-looped).
got="$(cond -n $P get gateway lab-gateway)"
if [[ " $got" == *" Programmed=True "* ]]; then ok "#10 AC3 Gateway platform/lab-gateway is Programmed=True"
else bad "#10 AC3 Gateway platform/lab-gateway is Programmed=True: $got"; fi
got="$(cond -n $P get deployment lab-gateway)"
ready="$(k -n $P get deployment lab-gateway -o jsonpath='{.status.readyReplicas}' 2>/dev/null)"
if [[ " $got" == *" Available=True "* && "${ready:-0}" -ge 1 ]]; then ok "#10 AC3 proxy Deployment lab-gateway is Available ($ready ready)"
else bad "#10 AC3 proxy Deployment lab-gateway is Available: $got, ready=${ready:-0}"; fi

# AC4
if out="$(k get namespace agentgateway-system 2>&1)"; then bad "#10 AC4 namespace agentgateway-system does not exist: $out"
elif grep -q NotFound <<<"$out"; then ok "#10 AC4 namespace agentgateway-system does not exist"
else bad "#10 AC4 namespace agentgateway-system does not exist: $out"; fi
n_ctrl="$(k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" --field-selector=status.phase=Running -o name 2>/dev/null | wc -l)"
n_proxy="$(k -n $P get pods -l "$PROXY_SEL" --field-selector=status.phase=Running -o name 2>/dev/null | wc -l)"
elsewhere="$(k get pods -A -l "$CTRL_SEL" -o jsonpath='{range .items[*]}{.metadata.namespace}{"\n"}{end}' 2>/dev/null; k get pods -A -l "$PROXY_SEL" -o jsonpath='{range .items[*]}{.metadata.namespace}{"\n"}{end}' 2>/dev/null)"
if ((n_ctrl >= 1 && n_proxy >= 1)) && ! grep -qv "^$P\$" <<<"$elsewhere"; then
  ok "#10 AC4 controller and proxy pods run in $P only"
else bad "#10 AC4 controller and proxy pods run in $P only: controller=$n_ctrl proxy=$n_proxy, namespaces: $(sort -u <<<"$elsewhere" | tr '\n' ' ')"; fi
SA=system:serviceaccount:$P:agentgateway
# A SubjectAccessReview, not `auth can-i --as`: the VM verify identity can't impersonate (#142).
mine="$(can_as "$SA" create deployments $P apps)"
other="$(can_as "$SA" create deployments tools apps)"
if [[ "$mine" != yes ]]; then bad "#10 AC4 controller can't create Deployments outside $P: control failed, can't in $P either ($mine)"
elif [[ "$other" == no ]]; then ok "#10 AC4 controller can create Deployments in $P but not in tools"
else bad "#10 AC4 controller can't create Deployments outside $P: tools says '$other'"; fi

# AC5: requests and limits on every container of both pods; proxy's equal AgentgatewayParameters;
# the sum of memory limits leaves >= 1Gi of the 1536Mi quota for agentregistry and Postgres.
RES='{range .items[*].spec.initContainers[*]}{.name} {.resources.requests.cpu} {.resources.requests.memory} {.resources.limits.cpu} {.resources.limits.memory}{"\n"}{end}{range .items[*].spec.containers[*]}{.name} {.resources.requests.cpu} {.resources.requests.memory} {.resources.limits.cpu} {.resources.limits.memory}{"\n"}{end}'
rows="$(k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" -o jsonpath="$RES" 2>&1; k -n $P get pods -l "$PROXY_SEL" -o jsonpath="$RES" 2>&1)"
missing="$(awk 'NF && NF < 5 {print $1}' <<<"$rows" | sort -u | tr '\n' ' ')"
if [[ -n "$rows" && -z "$missing" ]]; then ok "#10 AC5 every controller and proxy container has CPU/memory requests and limits"
else bad "#10 AC5 every controller and proxy container has CPU/memory requests and limits: missing on '${missing:-no pods}'"; fi
want="$(k -n $P get agentgatewayparameters lab-gateway -o jsonpath='{.spec.resources.requests.cpu} {.spec.resources.requests.memory} {.spec.resources.limits.cpu} {.spec.resources.limits.memory}' 2>&1)"
got="$(k -n $P get deployment lab-gateway -o jsonpath='{.spec.template.spec.containers[0].resources.requests.cpu} {.spec.template.spec.containers[0].resources.requests.memory} {.spec.template.spec.containers[0].resources.limits.cpu} {.spec.template.spec.containers[0].resources.limits.memory}' 2>&1)"
if [[ -n "${want// /}" && "$want" == "$got" ]]; then ok "#10 AC5 proxy resources come from AgentgatewayParameters ($got)"
else bad "#10 AC5 proxy resources come from AgentgatewayParameters: parameters '$want', proxy '$got'"; fi
# Memory limits of the running pods, in Mi (the values here use Mi; anything else fails the check).
sum="$(awk 'NF == 5 {v=$5; if (v ~ /Mi$/) s += v+0; else bad=1} END {print bad ? "?" : s+0}' <<<"$rows")"
if [[ "$sum" != "?" ]] && ((sum > 0 && sum <= 512)); then ok "#10 AC5 memory limits total ${sum}Mi <= 512Mi (>= 1Gi of the 1536Mi quota left)"
else bad "#10 AC5 memory limits total <= 512Mi: got '${sum}' (Mi; ? = a unit other than Mi)"; fi

# AC6: running images and the Helm release are exactly v1.7.0.
imgs="$(k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1) | $(k -n $P get pods -l "$PROXY_SEL" -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1)"
if [[ "$imgs" == "$CTRL_IMAGE | $PROXY_IMAGE" ]]; then ok "#10 AC6 controller and proxy run $CTRL_IMAGE and $PROXY_IMAGE"
else bad "#10 AC6 controller and proxy run $CTRL_IMAGE and $PROXY_IMAGE: got $imgs"; fi
got="$(helm_list "$NAMESPACE" "$RELEASE")"
if grep -q "\"chart\":\"agentgateway-$CHART_VERSION\"" <<<"$got" && grep -q '"status":"deployed"' <<<"$got"; then
  ok "#10 AC6 Helm release $RELEASE is chart agentgateway-$CHART_VERSION, deployed"
else bad "#10 AC6 Helm release $RELEASE is chart agentgateway-$CHART_VERSION, deployed: $got"; fi

# AC7: NetworkPolicies. Probes run from pods that have been up for $SETTLE s: a fresh pod is open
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
# #50: a gateway client (curl), and in e2e a private target listening on 443 plus its control.
start_probe $P smoke-gw-client "lab.ai/gateway-client=true" "$CURL_IMAGE"
probes=("$P/smoke-ctrl" "$P/smoke-proxy" "$P/smoke-none" tools/smoke-client "$P/smoke-gw-client")
# #51: a curl pod in the node's network namespace, i.e. "on the VM" (where sshd lands the tunnel).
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
# #22: smoke-only copies of lab-cli in realm contoso (5 min and 10 s tokens), deleted on exit.
ct_start agentgateway || bad "#22 smoke clients for Marta's tokens in realm contoso: couldn't create them"
# TCP connect test: prints OPEN or CLOSED.
tcp() { k -n "$1" exec "$2" -- sh -c "nc -z -w 5 $3 $4 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }
api="$(tcp $P smoke-ctrl kubernetes.default.svc 443)"
xds="$(tcp $P smoke-proxy agentgateway.$P.svc 9978)"
if [[ "$api" == OPEN ]]; then ok "#10 AC7 controller pods can reach the API server"
else bad "#10 AC7 controller pods can reach the API server: $api"; fi
if [[ "$xds" == OPEN ]]; then ok "#10 AC7 proxy pods can reach the controller's xDS port 9978"
else bad "#10 AC7 proxy pods can reach the controller's xDS port 9978: $xds"; fi
if [[ "$api" != OPEN || "$xds" != OPEN ]]; then
  echo "SKIP #10 AC7 other platform pods reach neither (a control above failed, so blocking proves nothing)"
elif [[ "$(tcp $P smoke-none kubernetes.default.svc 443)" == CLOSED && "$(tcp $P smoke-none agentgateway.$P.svc 9978)" == CLOSED ]]; then
  ok "#10 AC7 other platform pods reach neither the API server nor xDS"
else bad "#10 AC7 other platform pods reach neither the API server nor xDS: one is open"; fi
# Blocked check: tools -> proxy. Control: the API server's service proxy reaches the listener
# from the node (not subject to pod NetworkPolicies) and gets agentgateway's answer.
svc_type="$(k -n $P get service lab-gateway -o jsonpath='{.spec.type}' 2>&1)"
if [[ "$svc_type" == ClusterIP ]]; then ok "#10 AC7 proxy Service lab-gateway is ClusterIP (no host port)"
else bad "#10 AC7 proxy Service lab-gateway is ClusterIP: got $svc_type"; fi
control="$(k get --raw "/api/v1/namespaces/$P/services/http:lab-gateway:80/proxy/" -v=8 2>&1)"
if ! grep -q "route not found" <<<"$control"; then
  echo "SKIP #10 AC7 a pod in tools can't reach the proxy (control: the listener didn't answer via the API server: $(grep -m1 -oE 'Response Status: .*' <<<"$control"))"
elif [[ "$(tcp tools smoke-client lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "#10 AC7 a pod in tools can't reach the proxy (the listener answers via the API server)"
else bad "#10 AC7 a pod in tools can't reach the proxy: tools reached lab-gateway:80"; fi

# ---------------------------------------------------------------- #50 model aliases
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
NMODELS=$(($(wc -l <<<"$CONCRETE") + 3))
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

# AC1: concrete models Internal with provider + Secret; aliases public virtual models.
while read -r name prov secret match; do
  got="$(k -n $P get agentgatewaymodel "$name" -o jsonpath='{.spec.visibility}|{.spec.provider}|{.spec.policies.auth.secretRef.name}|{.spec.policies.auth.secretRef.key}|{.spec.match.model}' 2>&1)"
  if [[ "$got" == "Internal|$prov|$secret||$match" || "$got" == "Internal|$prov|$secret|Authorization|$match" ]]; then
    ok "#50 AC1 $name is Internal, $prov $match, key Authorization of Secret $secret"
  else bad "#50 AC1 $name is Internal, $prov $match, key Authorization of Secret $secret: got '$got'"; fi
done <<<"$CONCRETE"
while read -r alias target; do
  got="$(k -n $P get agentgatewaymodel "$alias" -o jsonpath='{.spec.visibility}|{.spec.provider}|{.spec.virtualModel.failover.targets[?(@.priority==0)].modelRef.name}' 2>&1)"
  if [[ "$got" == "||$target" || "$got" == "Public||$target" ]]; then ok "#50 AC1 alias $alias is a public virtual model -> $target (priority 0)"
  else bad "#50 AC1 alias $alias is a public virtual model -> $target (priority 0): got '$got'"; fi
done <<<"$ALIASES"
got="$(k -n $P get agentgatewaymodel -o jsonpath='{range .items[*]}{.metadata.name}:{range .status.parents[*].conditions[*]}{.type}={.status},{end} {end}' 2>&1)"
notready="$(tr ' ' '\n' <<<"$got" | awk -F: 'NF && !($2 ~ /Accepted=True/ && $2 ~ /ResolvedRefs=True/) {print $1}' | tr '\n' ' ')"
if [[ $(wc -w <<<"$got") -eq $NMODELS && -z "$notready" ]]; then ok "#50 AC1 all $NMODELS models are Accepted and ResolvedRefs (Secrets resolved)"
else bad "#50 AC1 all $NMODELS models are Accepted and ResolvedRefs: '${notready:-$got}'"; fi
ct_refresh
ids="$(k -n $P exec smoke-gw-client -- curl -sS -m "$TIMEOUT" -H "authorization: Bearer $CT_TOKEN" "$GW/v1/models" 2>&1 | python3 -c 'import json, sys
try: print(" ".join(sorted(m["id"] for m in json.load(sys.stdin)["data"])))
except Exception as e: print("unparseable:", e)')"
if [[ "$ids" == "coder fast judge" ]]; then ok "#50 AC1 GET /v1/models lists only coder fast judge"
else bad "#50 AC1 GET /v1/models lists only coder fast judge: got '$ids'"; fi

# ---------------------------------------------------------------- #22 JWT on listener http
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
if [[ "$with" != 200 ]]; then bad "#22 AC1 listener http: Marta's token gets 200 (control): got '$with'"
elif [[ "$without" == 401 ]]; then ok "#22 AC1 listener http: no token -> 401; Marta's token -> 200"
else bad "#22 AC1 listener http: no token -> 401: got '$without'"; fi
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
  echo "SKIP #22 AC1 an altered or expired token gets 401 (control: the fresh 10 s token got '$fresh')"
else
  if [[ "$bent" == 401 ]]; then ok "#22 AC1 listener http: a token with an altered signature -> 401 (unaltered: 200)"
  else bad "#22 AC1 listener http: a token with an altered signature -> 401: got '$bent'"; fi
  if ! smoke_full; then echo "SKIP #22 AC1 an expired token gets 401 (waits 75 s; nightly: SMOKE_FULL=1)"
  else
    wait_s=$((exp + 65 - $(date +%s))); ((wait_s > 0)) && sleep "$wait_s"
    old="$(jchat "$short")"
    if [[ "$old" == 401 ]]; then ok "#22 AC1 listener http: the 10 s token, expired past the 60 s leeway -> 401 (fresh: 200)"
    else bad "#22 AC1 listener http: an expired token -> 401: got '$old'"; fi
  fi
fi

# AC2: each alias answers 200 with content. e2e: the mock names the concrete model that served it.
fast_ok=0
while read -r alias target; do
  out="$(chat "$alias")"; c="$(content "$out")"
  if [[ "$(code "$out")" != 200 || -z "$c" ]]; then bad "#50 AC2 model $alias returns 200 with content: $(code "$out") $(brief "$out")"
  elif [[ "${LAB_ENV:-}" == e2e && "$c" != "mock $target" ]]; then bad "#50 AC2 model $alias is served by $target: got '$c'"
  else ok "#50 AC2 model $alias returns 200 with content ('$c')"; [[ $alias == fast ]] && fast_ok=1; fi
done <<<"$ALIASES"

# AC3: concrete model IDs and unknown names are rejected. Control: alias fast works (AC2).
for m in openai/gpt-oss-20b gemini-3.6-flash no-such-model; do
  if ((fast_ok == 0)); then echo "SKIP #50 AC3 model $m is rejected (control: fast failed)"; continue; fi
  out="$(chat "$m")"
  if [[ "$(code "$out")" == 4?? ]]; then ok "#50 AC3 model $m is rejected with $(code "$out")"
  else bad "#50 AC3 model $m is rejected: $(code "$out") $(brief "$out")"; fi
done

# AC4: only labelled clients reach the proxy. Control: the labelled client got 200 (AC2).
# smoke-none has no egress at all (default-deny); in e2e, smoke-egress-ctl may send to the proxy
# (e2e policy), so its CLOSED proves the proxy's own ingress rule is selective.
if ((fast_ok == 0)); then echo "SKIP #50 AC4 an unlabelled platform pod can't connect to the proxy (control: labelled client failed)"
elif [[ "$(tcp $P smoke-none lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "#50 AC4 an unlabelled platform pod can't connect to the proxy (a labelled one gets 200)"
else bad "#50 AC4 an unlabelled platform pod can't connect to the proxy: it connected"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP #50 AC4 proxy ingress rejects unlabelled pods whose egress allows it (e2e helper policy)"
elif ((fast_ok == 0)); then echo "SKIP #50 AC4 proxy ingress rejects unlabelled pods whose egress allows it (control failed)"
elif [[ "$(tcp $P smoke-egress-ctl lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "#50 AC4 proxy ingress rejects unlabelled pods whose egress allows it"
else bad "#50 AC4 proxy ingress rejects unlabelled pods whose egress allows it: it connected"; fi

# AC5: only the proxy reaches public 443, and never private IPs.
pub="$(tcp $P smoke-proxy 1.1.1.1 443)"
if [[ "$pub" == OPEN ]]; then ok "#50 AC5 a proxy-labelled pod reaches public 1.1.1.1:443"
elif strict; then bad "#50 AC5 a proxy-labelled pod reaches public 1.1.1.1:443: $pub"
else echo "SKIP #50 AC5 a proxy-labelled pod reaches public 1.1.1.1:443 (no direct internet here: $pub)"; fi
if [[ "$pub" != OPEN ]]; then echo "SKIP #50 AC5 an unlabelled platform pod can't reach 1.1.1.1:443 (control above failed)"
elif [[ "$(tcp $P smoke-none 1.1.1.1 443)" == CLOSED ]]; then ok "#50 AC5 an unlabelled platform pod can't reach 1.1.1.1:443"
else bad "#50 AC5 an unlabelled platform pod can't reach 1.1.1.1:443: it connected"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP #50 AC5 a proxy-labelled pod can't reach a private pod IP on 443 (e2e helper policies)"
else
  tip="$(k -n $P get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  if [[ -z "$tip" || "$(tcp $P smoke-egress-ctl "$tip" 443)" != OPEN ]]; then
    echo "SKIP #50 AC5 a proxy-labelled pod can't reach a private pod IP on 443 (control: target ${tip:-without IP} not reachable)"
  elif [[ "$(tcp $P smoke-proxy "$tip" 443)" == CLOSED ]]; then
    ok "#50 AC5 a proxy-labelled pod can't reach a private pod IP on 443 ($tip; the control pod can)"
  else bad "#50 AC5 a proxy-labelled pod can't reach a private pod IP on 443: reached $tip"; fi
fi

# AC6: e2e models differ from the VM only in baseURL (the mock); the VM uses provider defaults.
while read -r name prov _; do
  got="$(k -n $P get agentgatewaymodel "$name" -o jsonpath='{.spec.provider} {.spec.baseURL}' 2>&1)"
  want="$prov "; [[ "${LAB_ENV:-}" == e2e ]] && want="$prov http://llm-mock.$P.svc.cluster.local:8080/$name"
  if [[ "$got" == "$want" ]]; then ok "#50 AC6 $name: provider $prov, baseURL '${got#* }'"
  else bad "#50 AC6 $name: want '$want', got '$got'"; fi
done <<<"$CONCRETE"
if [[ "${LAB_ENV:-}" == e2e ]]; then
  log="$(k -n $P logs deployment/llm-mock --tail=200 2>&1)"
  if grep -q 'POST /gemini-flash/v1beta/models/gemini-3.6-flash:generateContent HTTP/1.1" 200' <<<"$log" &&
    grep -q 'POST /groq-gpt-oss-20b/chat/completions HTTP/1.1" 200' <<<"$log"; then
    ok "#50 AC6 the mock served Gemini (generateContent) and Groq (chat/completions) requests"
  else bad "#50 AC6 the mock served Gemini and Groq requests: $(tail -3 <<<"$log" | tr '\n' ' ')"; fi
fi

# AC7: missing provider Secrets are reported with a pointer to #9. Read-only: the check runs
# against tools (which has none) with platform as the control.
if ! secrets_readable $P; then echo "SKIP #50 AC7, #139 AC5 the owner's Secrets and check-secret*.sh ($SMOKE_NO_SECRETS)"
else
  if ! ./check-secrets.sh $P >/dev/null 2>&1; then bad "#50 AC7 check-secrets.sh fails without the Secrets: control failed, it fails in $P too"
  elif out="$(./check-secrets.sh tools 2>&1)"; then bad "#50 AC7 check-secrets.sh fails without the Secrets: passed in tools"
  elif ! grep -q '#9' <<<"$out"; then bad "#50 AC7 check-secrets.sh fails without the Secrets: message doesn't point to #9: $out"
  else ok "#50 AC7 check-secrets.sh fails without the Secrets and points to #9 (passes in $P)"; fi
  # #139 AC5: Flux applies the models whatever the Secrets; the preflight is now this smoke check,
  # with check-secrets.sh's own message.
  if out="$(./check-secrets.sh $P 2>&1)"; then ok "#139 AC5 the provider Secrets are present in $P ($out)"
  else bad "#139 AC5 the provider Secrets are present in $P: $out"; fi
fi

# ---------------------------------------------------------------- #51 loopback NodePort
# AC1 (kube-proxy nodeport-addresses=127.0.0.1/32 on k3d and the VM) is what AC3 + AC4 observe;
# the config file logic is tested in scripts/tests/run.sh.
NP=lab-gateway-nodeport
# AC2: NodePort 30080 -> the proxy's port 80, selecting exactly what the proxy Service selects.
got="$(k -n $P get service $NP -o jsonpath='{.spec.type} {.spec.ports[*].nodePort} {.spec.ports[*].targetPort}' 2>&1)"
sel="$(k -n $P get service $NP -o jsonpath='{.spec.selector}' 2>&1)"
want_sel="$(k -n $P get service lab-gateway -o jsonpath='{.spec.selector}' 2>&1)"
if [[ "$got" == "NodePort 30080 80" && -n "$want_sel" && "$sel" == "$want_sel" ]]; then
  ok "#51 AC2 Service $NP is NodePort 30080 -> proxy port 80 (selector of Service lab-gateway)"
else bad "#51 AC2 Service $NP is NodePort 30080 -> proxy port 80: got '$got', selector '$sel' (want '$want_sel')"; fi
eps="$(k -n $P get endpointslices -l kubernetes.io/service-name=$NP -o jsonpath='{.items[*].endpoints[*].addresses[*]}' 2>&1 | tr ' ' '\n' | sort | xargs)"
proxy_ips="$(k -n $P get pods -l "$PROXY_SEL,app.kubernetes.io/name=lab-gateway" -o jsonpath='{.items[*].status.podIP}' 2>&1 | tr ' ' '\n' | sort | xargs)"
if [[ -n "$eps" && "$eps" == "$proxy_ips" ]]; then ok "#51 AC2 Service $NP routes to the proxy pods only ($eps)"
else bad "#51 AC2 Service $NP routes to the proxy pods only: endpoints '$eps', proxy pods '$proxy_ips'"; fi
got="$(k -n $P get networkpolicy $NP -o jsonpath='{.spec.podSelector.matchLabels}|{.spec.policyTypes}|{.spec.ingress[*].from[*].ipBlock.cidr}|{.spec.ingress[*].ports[*].port}' 2>&1)"
if [[ "$got" == '{"gateway.networking.k8s.io/gateway-name":"lab-gateway"}|["Ingress"]|10.42.0.1/32|80' ]]; then
  ok "#51 AC2 NetworkPolicy $NP allows the node (10.42.0.1) to the proxy's port 80"
else bad "#51 AC2 NetworkPolicy $NP allows the node (10.42.0.1) to the proxy's port 80: got '$got'"; fi

# AC3: from the node, 127.0.0.1:30080 answers model fast with 200.
lo_ok=0
out="$(chat fast $SMOKE_NODE_NS/smoke-node http://127.0.0.1:30080)"; c="$(content "$out")"
if [[ "$(code "$out")" == 200 && -n "$c" ]]; then ok "#51 AC3 from the node, 127.0.0.1:30080 model fast returns 200 ('$c')"; lo_ok=1
else bad "#51 AC3 from the node, 127.0.0.1:30080 model fast returns 200: $(code "$out") $(brief "$out")"; fi

# AC4: every InternalIP of the node (the VM has an IPv4 and an IPv6 one, both public) refuses
# :30080 (curl exit 7). Control: AC3. curl's stderr goes to its stdout inside the pod, so its
# error text can't interleave with the trailing " rc=N" across the two exec streams.
node_ips="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}' 2>&1)"
if ((lo_ok == 0)); then echo "SKIP #51 AC4 the node's InternalIPs refuse :30080 (control: 127.0.0.1:30080 failed)"
elif [[ -z "$node_ips" || ! "$node_ips" =~ ^[0-9a-fA-F.:\ ]+$ ]]; then bad "#51 AC4 the node's InternalIPs refuse :30080: no InternalIP ('$node_ips')"
else
  for ip in $node_ips; do
    host="$ip"; [[ "$ip" == *:* ]] && host="[$ip]"
    if [[ "$ip" == 127.* || "$ip" == ::1 ]]; then bad "#51 AC4 the node's InternalIP $ip:30080 is refused: InternalIP is loopback"; continue; fi
    out="$(k -n $SMOKE_NODE_NS exec smoke-node -- sh -c "curl -gsS -m 5 -o /dev/null -w '%{http_code}' \
      -H 'content-type: application/json' -d '{\"model\":\"fast\",\"messages\":[{\"role\":\"user\",\"content\":\"ok\"}]}' \
      'http://$host:30080/v1/chat/completions' 2>&1; echo \" rc=\$?\"" 2>&1)"
    if [[ "$out" == *" rc=7" ]]; then ok "#51 AC4 the node's InternalIP $host:30080 refuses the connection (127.0.0.1 answers)"
    else bad "#51 AC4 the node's InternalIP $host:30080 refuses the connection: $(tr '\n' ' ' <<<"$out")"; fi
  done
fi

# AC1 gate: every node binds NodePorts to loopback, so the NodePort is never public (e.g. a deploy
# before #52's bootstrap). Unit-tested in scripts/tests/run.sh. #139 AC5: Flux applies the Service
# whatever the node args, so this preflight is a smoke check with check-nodeports.sh's message;
# AC4 above proves the port refuses every non-loopback address.
if out="$(./check-nodeports.sh 2>&1)"; then ok "#51 AC1 #139 AC5 every node runs kube-proxy nodeport-addresses=127.0.0.1/32 (k3s.io/node-args)"
else bad "#51 AC1 #139 AC5 every node runs kube-proxy nodeport-addresses=127.0.0.1/32: $out"; fi

# ---------------------------------------------------------------- #65 Gemini tool schemas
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

# AC1 control (e2e): the mock rejects exclusiveMinimum like the Gemini API, and accepts the rest.
mock_ok=1
if [[ "${LAB_ENV:-}" == e2e ]]; then
  # shellcheck disable=SC2016 # $1 expands in the mock pod's sh
  gem='wget -q -O /dev/null --header "x-goog-api-key: fake" --header "content-type: application/json" --post-data "$1" http://127.0.0.1:8080/gemini-flash/v1beta/models/gemini-3.6-flash:generateContent 2>&1; echo rc=$?'
  decl='{"contents":[{"role":"user","parts":[{"text":"hi"}]}],"tools":[{"functionDeclarations":[{"name":"get_page","parameters":{"type":"object","properties":{"n":{"type":"integer"MIN}}}}]}]}'
  with="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "${decl/MIN/,\"exclusiveMinimum\":0}" 2>&1 | tail -1)"
  without="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "${decl/MIN/}" 2>&1 | tail -1)"
  if [[ "$with" == rc=1 && "$without" == rc=0 ]]; then ok "#65 AC1 control: the e2e Gemini mock rejects exclusiveMinimum (400) and accepts the same tool without it"
  else bad "#65 AC1 control: the mock rejects exclusiveMinimum: with '$with', without '$without'"; mock_ok=0; fi
fi
# AC1 config: the workaround sits on the Gemini models only.
# (#65: tools on Gemini, #130: plus messages; #67: messages on Groq; OpenRouter: none.)
for name in gemini-flash gemini-flash-lite groq-gpt-oss-20b groq-gpt-oss-120b groq-qwen-27b openrouter-gemma; do
  got="$(k -n $P get agentgatewaymodel "$name" -o jsonpath='{.spec.policies.transformations[*].field}' 2>&1)"
  want=""; tag="#65 AC1"
  case "$name" in gemini-*) want="tools messages" tag="#65 AC1, #130 AC2" ;; groq-*) want=messages tag="#67 AC2" ;; esac
  if [[ "$got" == "$want" ]]; then ok "$tag $name: transformations on '${want:-nothing}'"
  else bad "$tag $name: transformations on '${want:-nothing}', got '$got'"; fi
done
# AC1: coder (Gemini first) answers a tool request with a tool call.
before400=$(m400)
out1="$(toolreq coder | post)"; tc="$(toolcall "$out1")"; id1="${tc% *}"
if [[ "$(code "$out1")" == 200 && "${tc#* }" == get_page ]]; then
  if [[ "${LAB_ENV:-}" == e2e && "$id1" != *__thought__mock-sig-gemini-flash ]]; then
    bad "#65 AC1 coder tool call carries gemini-flash's thought signature in its id: got id '$id1'"
  else ok "#65 AC1 coder with an exclusiveMinimum/exclusiveMaximum tool returns 200 and a get_page tool call"; fi
else bad "#65 AC1 coder with an exclusiveMinimum/exclusiveMaximum tool returns a tool call: $(code "$out1") $(brief "$out1")"; fi
# Only the native Gemini provider puts __thought__ into the id: without it, a fallback (OpenRouter)
# served the call and the workaround wasn't exercised in this run.
if [[ "${LAB_ENV:-}" != e2e && -n "$id1" ]]; then
  if [[ "$id1" == *__thought__* ]]; then ok "#65 AC1 the tool call came from Gemini (thought signature in the id)"
  else echo "SKIP #65 AC1 served by Gemini: a fallback tier answered (no __thought__ in the id), workaround not exercised"; fi
fi
if [[ "${LAB_ENV:-}" == e2e ]]; then
  if ((mock_ok == 0)); then echo "SKIP #65 AC1 the fields never reached Gemini (control failed)"
  elif (($(m400) == before400)); then ok "#65 AC1 the fields never reached the Gemini mock (no new 400)"
  else bad "#65 AC1 the fields never reached the Gemini mock: it answered 400"; fi
fi
# #207: an MCP tool without arguments (contoso-hr's) next to one with arguments. The e2e mock rejects
# an object schema without properties like the Gemini API (control below) and names, in the call's
# args, the declarations that still have parameters.
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP #207 AC1-AC2 coder with a tool without arguments (e2e mock)"
else
  empty='{"contents":[{"role":"user","parts":[{"text":"hi"}]}],"tools":[{"functionDeclarations":[{"name":"get_my_absences","parameters":{"type":"object","properties":{}}}]}]}'
  ctl="$(k -n $P exec deploy/llm-mock -- sh -c "$gem" _ "$empty" 2>&1 | tail -1)"
  out="$(python3 -c 'import json
page = {"type": "function", "function": {"name": "get_page", "description": "Get page n of the Contoso handbook",
        "parameters": {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}}}
mine = {"type": "function", "function": {"name": "get_my_absences", "description": "My absences",
        "parameters": {"type": "object", "properties": {}}}}
print(json.dumps({"model": "coder", "max_tokens": 256, "tools": [page, mine], "tool_choice": "required",
                  "messages": [{"role": "user", "content": "Call get_my_absences."}]}))' | post)"
  got="$(sed '$d' <<<"$out" | python3 -c 'import json, sys
try:
    c = json.load(sys.stdin)["choices"][0]["message"]["tool_calls"][0]
    print(c["function"]["name"], c["id"].split("__thought__")[-1], json.loads(c["function"]["arguments"]).get("params"))
except Exception: print("none")')"
  if [[ "$ctl" != rc=1 ]]; then echo "SKIP #207 AC1 coder calls a tool without arguments (control: the mock accepted an empty object schema: $ctl)"
  elif [[ "$(code "$out")" == 200 && "$got" == "get_my_absences mock-sig-gemini-flash "* ]]; then
    ok "#207 AC1 coder calls get_my_absences (no arguments) on gemini-flash; the mock rejects its raw schema (400)"
  else bad "#207 AC1 coder calls a tool without arguments on gemini-flash: $(code "$out") '$got' $(brief "$out")"; fi
  if [[ "$got" == *" get_page" ]]; then ok "#207 AC2 the tool with arguments kept its parameters (get_page), the empty one lost them"
  else bad "#207 AC2 only get_page keeps parameters: got '$got'"; fi
fi
# AC2: the second turn echoes the tool call id (the gateway keeps the thought signature in it).
if [[ -z "$id1" ]]; then echo "SKIP #65 AC2 second tool turn returns 200 (AC1 returned no tool call)"
else
  out2="$(toolreq coder 0 "$id1" 'Page 2: holidays are in August.' | post)"; c2="$(content "$out2")"
  # A real model may answer the second turn with another tool call instead of text: also fine.
  [[ -z "$c2" && "${LAB_ENV:-}" != e2e ]] && c2="$(toolcall "$out2" | sed 's/^.* /tool call /')"
  if [[ "$(code "$out2")" != 200 || -z "$c2" ]]; then bad "#65 AC2 second tool turn returns 200: $(code "$out2") $(brief "$out2")"
  elif [[ "${LAB_ENV:-}" == e2e && "$c2" != "mock gemini-flash tool result ok" ]]; then bad "#65 AC2 second tool turn reached gemini-flash with the signature: got '$c2'"
  else ok "#65 AC2 second tool turn (id echoed back) returns 200 ('$c2')"; fi
  if [[ "${LAB_ENV:-}" == e2e ]]; then # control: without the signature in the id, Gemini says 400
    outc="$(toolreq coder 0 "${id1%%__thought__*}" 'Page 2: holidays are in August.' | post)"
    if [[ "$(code "$outc")" == 400 ]] && grep -q thought_signature <<<"$outc"; then
      ok "#65 AC2 control: the same turn with the signature cut from the id gets 400 thought_signature"
    else bad "#65 AC2 control: the turn without the signature gets 400: $(code "$outc") $(brief "$outc")"; fi
  fi
fi
# AC3 (e2e): other providers get the tools unchanged; message text is never touched.
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP #65 AC3 Groq gets tools unchanged, message text untouched (e2e; #50 AC2 is the VM control)"
else
  c="$(content "$(toolreq fast | post)")"
  if [[ "$c" == "mock groq-gpt-oss-20b saw exclusiveMinimum" ]]; then ok "#65 AC3 fast (Groq) still receives exclusiveMinimum"
  else bad "#65 AC3 fast (Groq) still receives exclusiveMinimum: got '$c'"; fi
  c="$(content "$(post <<<'{"model":"coder","messages":[{"role":"user","content":"What does \"exclusiveMinimum\":0 mean in JSON Schema?"}]}')")"
  if [[ "$c" == "mock gemini-flash saw literal" ]]; then ok "#65 AC3 coder message text containing \"exclusiveMinimum\":0 reaches Gemini unchanged"
  else bad "#65 AC3 coder message text reaches Gemini unchanged: got '$c'"; fi
fi
# AC4 (e2e): a 150 KB request (a large OpenCode prompt) with the tool still works.
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP #65 AC4 a 150 KB tool request works (e2e; VM call budget)"
else
  outb="$(toolreq coder 150000 | post)"
  if [[ "$(code "$outb")" == 200 && "$(toolcall "$outb")" == *get_page ]]; then ok "#65 AC4 a 150 KB coder tool request returns a tool call (limit 2 MiB)"
  else bad "#65 AC4 a 150 KB coder tool request returns a tool call: $(code "$outb") $(brief "$outb")"; fi
fi

# ---------------------------------------------------------------- #67 Groq reasoning_content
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
# AC1 control (e2e): the mock rejects reasoning_content on a Groq path like Groq, accepts it without.
if [[ "${LAB_ENV:-}" == e2e ]]; then
  # shellcheck disable=SC2016 # $1 expands in the mock pod's sh
  grq='wget -q -O /dev/null --header "authorization: Bearer fake" --header "content-type: application/json" --post-data "$1" http://127.0.0.1:8080/groq-gpt-oss-20b/chat/completions 2>&1; echo rc=$?'
  hist='{"model":"x","messages":[{"role":"user","content":"hi"},{"role":"assistant","content":"Hello"RC},{"role":"user","content":"ok"}]}'
  with="$(k -n $P exec deploy/llm-mock -- sh -c "$grq" _ "${hist/RC/,\"reasoning_content\":\"r\"}" 2>&1 | tail -1)"
  without="$(k -n $P exec deploy/llm-mock -- sh -c "$grq" _ "${hist/RC/}" 2>&1 | tail -1)"
  if [[ "$with" == rc=1 && "$without" == rc=0 ]]; then ok "#67 AC1 control: the e2e Groq mock rejects reasoning_content (400) and accepts the same turn without it"
  else bad "#67 AC1 control: the Groq mock rejects reasoning_content: with '$with', without '$without'"; fi
fi
# AC1: second turns on fast (and judge in e2e) return 200. AC2: content and tool calls survive.
for alias in fast judge; do
  if [[ "${LAB_ENV:-}" != e2e && "$alias" == judge ]]; then echo "SKIP #67 AC1 judge second turn (VM call budget: fast covers the Groq path)"; continue; fi
  out="$(turn2 "$alias" | post)"; c="$(content "$out")"
  if [[ "$(code "$out")" != 200 || -z "$c" ]]; then bad "#67 AC1 $alias second turn with reasoning_content returns 200: $(code "$out") $(brief "$out")"
  elif [[ "${LAB_ENV:-}" == e2e && "$c" != *"(assistant said: Hello there, tool_calls: 0)" ]]; then bad "#67 AC2 $alias history reaches Groq intact: got '$c'"
  else ok "#67 AC1 $alias second turn with reasoning_content returns 200 ('$c')"; fi
done
if [[ "${LAB_ENV:-}" == e2e ]]; then
  c="$(content "$(turn2 fast tool | post)")"
  if [[ "$c" == "mock groq-gpt-oss-20b (assistant said: , tool_calls: 1)" ]]; then ok "#67 AC2 a tool-call turn with reasoning_content keeps its tool call (only reasoning_content dropped)"
  else bad "#67 AC2 a tool-call turn with reasoning_content keeps its tool call: got '$c'"; fi
fi

# ---------------------------------------------------------------- #130 trailing assistant message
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
  if [[ "$with" == rc=1 && "$without" == rc=0 ]]; then ok "#130 AC2 control: the e2e Gemini mock rejects contents ending with a model turn (400) and accepts it ending with user"
  else bad "#130 AC2 control: the Gemini mock rejects a trailing model turn: with '$with', without '$without'"; fi
fi
# AC2: coder answers a request ending with an assistant message; in e2e the reply shows the
# max-steps text reached gemini-flash as the last (user) turn.
out="$(laststep coder | post)"; c="$(content "$out")"
if [[ "$(code "$out")" != 200 || -z "$c" ]]; then bad "#130 AC2 coder request ending with an assistant message returns 200: $(code "$out") $(brief "$out")"
elif [[ "${LAB_ENV:-}" == e2e && "$c" != "mock gemini-flash (last user turn: CRITICAL - MAXIMUM STEPS REACHED)" ]]; then bad "#130 AC2 the max-steps text reaches gemini-flash as the last user turn: got '$c'"
else ok "#130 AC2 coder request ending with an assistant message returns 200 ('$c')"; fi
# AC3 (e2e): Groq still gets the trailing assistant message as assistant (fast/judge unchanged).
if [[ "${LAB_ENV:-}" == e2e ]]; then
  c="$(content "$(laststep fast | post)")"
  # content() keeps 80 characters: enough to show the message arrived as the assistant's.
  if [[ "$c" == "mock groq-gpt-oss-20b (assistant said: CRITICAL - MAXIMUM STEPS REACHED."* ]]; then ok "#130 AC3 fast (Groq) still receives the trailing message as assistant"
  else bad "#130 AC3 fast (Groq) still receives the trailing message as assistant: got '$c'"; fi
fi

# ---------------------------------------------------------------- #11 failover
UNHEALTHY='!has(response.code) || response.code >= 500 || response.code == 429'
# AC1: each alias is a failover chain: >= 3 priorities, another provider than priority 0's,
# OpenRouter (:free, 50 requests/day) only alone in the last priority; README lists the chain.
chains="$(k -n $P get agentgatewaymodel -o json 2>&1 | python3 -c '
import json, sys
try: by = {i["metadata"]["name"]: i["spec"] for i in json.load(sys.stdin)["items"]}
except Exception as e: print("all BAD unreadable:", e); sys.exit()
for a in ("coder", "fast", "judge"):
    fo = (by.get(a, {}).get("virtualModel") or {}).get("failover")
    if not fo: print(a, "BAD no virtualModel.failover"); continue
    t = sorted(fo["targets"], key=lambda x: x.get("priority", 0))
    pr = [x.get("priority", 0) for x in t]
    names = [x["modelRef"]["name"] for x in t]
    prov = [by.get(n, {}).get("provider") for n in names]
    errs = []
    if len(set(pr)) < 3: errs.append("fewer than 3 priorities")
    first = {p for p, q in zip(prov, pr) if q == pr[0]}
    if not any(p not in first for p in prov): errs.append("no provider other than priority 0s")
    for n, p, q in zip(names, prov, pr):
        if p == "Openrouter" and (q != pr[-1] or pr.count(q) != 1): errs.append(n + " not alone in the last priority")
        if p == "Openrouter" and not by[n]["match"]["model"].endswith(":free"): errs.append(n + " not :free")
    print(a, ("BAD " + "; ".join(errs)) if errs else "OK " + " ".join(names))
')"
while read -r alias verdict rest; do
  if [[ "$verdict" == OK ]]; then ok "#11 AC1 alias $alias fails over ${rest// / → }"
  else bad "#11 AC1 alias $alias is a failover chain: $rest"; fi
done <<<"$chains"

# AC2: every concrete model evicts itself on 5xx/429 for >= 30 s.
while read -r name _; do
  # "@@" separates the fields: the condition itself contains "||".
  got="$(k -n $P get agentgatewaymodel "$name" -o jsonpath='{.spec.policies.health.unhealthyCondition}@@{.spec.policies.health.eviction.duration}' 2>&1)"
  secs="$(python3 -c 'import re, sys
m = re.fullmatch(r"((\d+)h)?((\d+)m(?!s))?((\d+)s)?((\d+)ms)?", sys.argv[1] or "x")
print(-1 if not m else int(m[2] or 0) * 3600 + int(m[4] or 0) * 60 + int(m[6] or 0))' "${got#*@@}")"
  if [[ "${got%%@@*}" == "$UNHEALTHY" ]] && ((secs >= 30)); then ok "#11 AC2 $name: unhealthy on '$UNHEALTHY', evicted ${got#*@@}"
  else bad "#11 AC2 $name: want '$UNHEALTHY' and eviction >= 30s, got '$got'"; fi
done <<<"$CONCRETE"

# AC3/AC4/AC6 (e2e): flip coder's priority-0 mock to "always 429" (with Retry-After: 1).
mock() { k -n $P exec deploy/llm-mock -- sh -c "$1" >/dev/null 2>&1; }
mocklog() { k -n $P logs deployment/llm-mock --tail=-1 2>/dev/null | grep -c "$1"; }
P0='POST /gemini-flash/v1beta/models/gemini-3.6-flash:generateContent HTTP/1.1"'
P1='POST /gemini-flash-lite/v1beta/models/gemini-3.5-flash-lite:generateContent HTTP/1.1"'
if [[ "${LAB_ENV:-}" != e2e ]]; then
  echo "SKIP #11 AC3 coder fails over to gemini-flash-lite and back (e2e: needs the switchable mock)"
  echo "SKIP #11 AC4 the first request that hits a 429 still returns 200 (e2e)"
  echo "SKIP #11 AC6 Retry-After doesn't shorten the 30 s eviction (e2e)"
elif ! smoke_full; then echo "SKIP #11 AC3 AC4 AC6, #65 AC1 failover, eviction, the 64 KiB limit and tools on the failover tier (waits ~40 s; nightly: SMOKE_FULL=1)"
else
  out="$(CHAT_TRIES=1 chat coder)"
  if [[ "$(code "$out")" != 200 || "$(content "$out")" != "mock gemini-flash" ]]; then
    for a in AC3 AC4 AC6; do echo "SKIP #11 $a failover checks (control: coder isn't served by gemini-flash before the 429: $(code "$out") $(content "$out"))"; done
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
      ok "#11 AC3 with gemini-flash at 429, 10/10 coder requests return 200 from gemini-flash-lite (mock: $d429 x 429 on p0, $d200 x 200 on p1)"
    else bad "#11 AC3 10 coder requests fail over: $n200/10 from gemini-flash-lite, mock $d429 x 429 on p0, $d200 x 200 on p1"; fi
    if ((d429 < 1)); then echo "SKIP #11 AC4 first request after the 429 returns 200 (control: the mock never returned 429)"
    elif [[ "$first" == "200 mock gemini-flash-lite" ]]; then ok "#11 AC4 the first request that hit the 429 still returned 200 (retried on the next priority)"
    else bad "#11 AC4 the first request that hit the 429 returns 200: got '$first'"; fi
    # Back to priority 0 once the eviction (30 s) ends; Retry-After: 1 must not end it early.
    mock 'rm -f /tmp/429-gemini-flash'; back=""
    while ((SECONDS - t0 < 80)); do
      out="$(CHAT_TRIES=1 chat coder)"
      [[ "$(content "$out")" == "mock gemini-flash" ]] && { back=$((SECONDS - t0)); break; }
      sleep 3
    done
    if ((d429 < 1)); then
      echo "SKIP #11 AC3 coder returns to gemini-flash after the eviction (control: the mock never returned 429)"
      echo "SKIP #11 AC6 Retry-After doesn't shorten the eviction (control: no eviction happened)"
    elif [[ -z "$back" ]]; then bad "#11 AC3 coder returns to gemini-flash after the eviction: still not after 80 s"
    else ok "#11 AC3 coder is back on gemini-flash ${back}s after the first 429"; fi
    if ((d429 < 1)); then :
    # A shortened eviction would re-probe gemini-flash during the 10 requests: exactly one 429.
    elif [[ -n "$back" ]] && ((back >= 25 && d429 == 1)); then ok "#11 AC6 the mock's Retry-After: 1 didn't shorten the 30 s eviction (one 429 in 10 requests, back after ${back}s)"
    else bad "#11 AC6 eviction lasts ~30 s despite Retry-After: 1: $d429 x 429 in 10 requests, back after '${back:-never}' s"; fi
    # Known v1.7.0 limit (README, owner decision on #11): bodies over 64 KiB aren't buffered for
    # retry, so that first request returns the 429. Fails if a future version lifts the limit.
    mock 'touch /tmp/429-gemini-flash'
    ct_refresh
    # shellcheck disable=SC2016 # $pad and $(...) expand inside the client pod
    big="$(k -n $P exec smoke-gw-client -- sh -c 'pad=$(head -c 70000 /dev/zero | tr "\0" a)
      printf "{\"model\":\"coder\",\"messages\":[{\"role\":\"user\",\"content\":\"%s\"}]}" "$pad" |
      curl -sS -m 10 -o /dev/null -w "%{http_code}" -H "authorization: Bearer $1" -H "content-type: application/json" --data-binary @- '"$GW"'/v1/chat/completions' big "$CT_TOKEN" 2>&1)"
    mock 'rm -f /tmp/429-gemini-flash'
    if ((d429 < 1)); then echo "SKIP #11 AC4 known limit over 64 KiB (control: the mock never returned 429)"
    elif [[ "$big" == 429 ]]; then ok "#11 AC4 known limit: a 70 KB request that hits the 429 gets it (no retry over 64 KiB)"
    else bad "#11 AC4 known limit: a 70 KB request that hits the 429 returns 429 (v1.7.0 doesn't retry over 64 KiB): got '$big'"; fi
    # #65 on the failover tier: with gemini-flash out, the tool request lands on gemini-flash-lite,
    # whose own transformation strips the fields too.
    mock 'touch /tmp/429-gemini-flash'
    outf="$(toolreq coder | post)"; tcf="$(toolcall "$outf")"
    mock 'rm -f /tmp/429-gemini-flash'
    if [[ "$(code "$outf")" == 200 && "$tcf" == *__thought__mock-sig-gemini-flash-lite\ get_page ]]; then
      ok "#65 AC1 with gemini-flash at 429, the tool request is served by gemini-flash-lite (fields stripped there too)"
    else bad "#65 AC1 tool request on the failover tier gemini-flash-lite: $(code "$outf") '$tcf' $(brief "$outf")"; fi
  fi
fi

# AC5: the proxy's access log names the alias, the provider and the provider model per request
# (fields agw.ai.original_model, gen_ai.provider.name, gen_ai.request.model).
plog="$(k -n $P logs deployment/lab-gateway --since=15m 2>&1)"
for a in coder fast judge; do
  line="$(grep -F "$a" <<<"$plog" | grep 'gen_ai.provider.name' | grep 'gen_ai.request.model' | grep -E "original_model[\"=: ]+\"?$a\b" | tail -1)"
  if [[ -n "$line" ]]; then
    ok "#11 AC5 access log for $a: $(grep -oE 'gen_ai\.(provider\.name|request\.model)[=:" ]+[^ ,"]+' <<<"$line" | tr '\n' ' ')"
  else bad "#11 AC5 access log names alias $a, its provider and model: no matching line in the last 15 min"; fi
done

# ---------------------------------------------------------------- #107 hang -> timeout -> failover
# AC1: a backend timeout on the listener turns a hung provider into a retryable 504 that evicts it
# (v1.7.0 has no timeout on AgentgatewayModel). 30 s + 0.5 s backoff + the next tier < 60 s.
BACKEND_TIMEOUT=30s
got="$(k -n $P get agentgatewaypolicy lab-gateway-timeout -o jsonpath='{.spec.targetRefs[0].name}/{.spec.targetRefs[0].sectionName} {.spec.backend.http.requestTimeout}' 2>&1)"
if [[ "$got" == "lab-gateway/http $BACKEND_TIMEOUT" ]]; then ok "#107 AC1 AgentgatewayPolicy lab-gateway-timeout: backend requestTimeout $BACKEND_TIMEOUT on lab-gateway/http"
else bad "#107 AC1 AgentgatewayPolicy lab-gateway-timeout sets backend requestTimeout $BACKEND_TIMEOUT on lab-gateway/http: got '$got'"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then
  echo "SKIP #107 AC1 coder fails over when gemini-flash hangs (e2e: needs the switchable mock; #50 AC2 is the VM check)"
elif ! smoke_full; then echo "SKIP #107 AC1 coder fails over when gemini-flash hangs (waits for the 30 s timeout; nightly: SMOKE_FULL=1)"
else
  # Control: coder is back on gemini-flash (#11 and #65 above evict it for >= 30 s).
  t0=$SECONDS out=""
  while ((SECONDS - t0 < 100)); do
    out="$(CHAT_TRIES=1 chat coder)"
    [[ "$(content "$out")" == "mock gemini-flash" ]] && break
    sleep 3
  done
  if [[ "$(content "$out")" != "mock gemini-flash" ]]; then
    # The mock is always there in e2e, so a failed control is a failure, not a SKIP that hides AC1.
    bad "#107 AC1 coder fails over when gemini-flash hangs: control failed, coder not back on gemini-flash after 100 s: $(code "$out") '$(content "$out")'"
  else
    mock 'touch /tmp/hang-gemini-flash'
    t1=$SECONDS; out="$(TIMEOUT=60 CHAT_TRIES=1 chat coder)"; secs=$((SECONDS - t1))
    # Evicted: the next request goes straight to gemini-flash-lite, well inside the e2e 10 s.
    t2=$SECONDS; out2="$(CHAT_TRIES=1 chat coder)"; secs2=$((SECONDS - t2))
    mock 'rm -f /tmp/hang-gemini-flash'
    if [[ "$(code "$out")" == 200 && "$(content "$out")" == "mock gemini-flash-lite" ]] && ((secs < 60)); then
      ok "#107 AC1 with gemini-flash hanging, coder returns 200 from gemini-flash-lite in ${secs}s"
    else bad "#107 AC1 with gemini-flash hanging, coder returns 200 from gemini-flash-lite within 60 s: $(code "$out") '$(content "$out")' after ${secs}s $(brief "$out")"; fi
    if [[ "$(code "$out2")" == 200 && "$(content "$out2")" == "mock gemini-flash-lite" ]] && ((secs2 < 10)); then
      ok "#107 AC1 the hung gemini-flash is evicted: the next coder request is served by gemini-flash-lite in ${secs2}s"
    else bad "#107 AC1 the hung gemini-flash is evicted, next coder request served by gemini-flash-lite at once: $(code "$out2") '$(content "$out2")' after ${secs2}s"; fi
  fi
fi

# ---------------------------------------------------------------- #14 traces
# Every request on lab-gateway is traced to the OTel collector (platform/observability), metadata
# only (ADR 0014). e2e reads each trace back from the Jaeger stand-in by its trace ID; the VM
# checks the collector's exporter counters after one real `fast` request (AC6).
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

# AC1: the policy on the Gateway, Accepted; the only ReferenceGrant in observability; the
# controller enforces grants for policy backendRefs (owner decision; v1.7.0's default ignores them).
T='{.spec.frontend.tracing'
got="$(k -n $P get agentgatewaypolicy lab-gateway-tracing -o jsonpath="{.spec.targetRefs[*].kind}/{.spec.targetRefs[*].name}/{.spec.targetRefs[*].sectionName} $T.backendRef.namespace}/$T.backendRef.name}:$T.backendRef.port} $T.protocol} $T.randomSampling}" 2>&1)"
want="Gateway/lab-gateway/ observability/otel-collector:4317 GRPC true"
acc="$(k -n $P get agentgatewaypolicy lab-gateway-tracing -o jsonpath='{range .status.ancestors[*].conditions[*]}{.type}={.status} {end}' 2>&1)"
if [[ "$got" == "$want" && " $acc" == *" Accepted=True "* ]]; then
  ok "#14 AC1 AgentgatewayPolicy lab-gateway-tracing: Gateway lab-gateway -> otel-collector.$O:4317 gRPC, randomSampling true, Accepted"
else bad "#14 AC1 AgentgatewayPolicy lab-gateway-tracing: want '$want' and Accepted=True, got '$got' / '$acc'"; fi
got="$(k -n $O get referencegrants -o jsonpath='{range .items[*]}{.metadata.name}: {range .spec.from[*]}{.group}/{.kind}/{.namespace} {end}-> {range .spec.to[*]}{.group}/{.kind}/{.name} {end}{"\n"}{end}' 2>&1)"
if [[ "$got" == "agentgateway-tracing: agentgateway.dev/AgentgatewayPolicy/platform -> /Service/otel-collector " ]]; then
  ok "#14 AC1 the only ReferenceGrant in $O lets AgentgatewayPolicies in $P name Service otel-collector"
else bad "#14 AC1 one ReferenceGrant in $O, AgentgatewayPolicy in $P -> Service otel-collector only: got '$got'"; fi
got="$(k -n $P get deployment agentgateway -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="AGW_BACKEND_REF_GRANT_MODE")].value}' 2>&1)"
if [[ "$got" == route-and-policy ]]; then ok "#14 AC1 the controller enforces ReferenceGrants for policy backendRefs (route-and-policy)"
else bad "#14 AC1 controller AGW_BACKEND_REF_GRANT_MODE=route-and-policy: got '$got'"; fi

# AC2: the proxy reaches the collector on 4317 and nothing new: its egress rules are xDS, public
# 443 and 4317; the collector admits it on 4317 only (4318 is for lab.ai/otel-client pods).
got="$(k -n $P get networkpolicy lab-gateway-proxy -o jsonpath='{range .spec.egress[*]}{.ports[*].port}{" "}{end}' 2>&1)"
otel4317="$(tcp $P smoke-proxy otel-collector.$O.svc 4317)"
if [[ "$got" == "9978 443 4317 " && "$otel4317" == OPEN ]]; then ok "#14 AC2 proxy egress is xDS, public 443 and the collector's 4317 (a proxy-labelled pod connects)"
else bad "#14 AC2 proxy egress ports '9978 443 4317' and 4317 reachable: got '$got', 4317 $otel4317"; fi
if [[ "$otel4317" != OPEN ]]; then echo "SKIP #14 AC2 the proxy can't reach the collector on 4318 (control: 4317 failed)"
elif [[ "$(tcp $P smoke-proxy otel-collector.$O.svc 4318)" == CLOSED ]]; then ok "#14 AC2 the proxy can't reach the collector on 4318 (4317 only)"
else bad "#14 AC2 the proxy can't reach the collector on 4318: it connected"; fi
got="$(k -n $O get networkpolicy otel-collector -o jsonpath='{range .spec.ingress[*]}{.from[*].podSelector.matchLabels}{.ports[*].port}{"\n"}{end}' 2>&1 | grep gateway-name)"
if [[ "$got" == '{"gateway.networking.k8s.io/gateway-name":"lab-gateway"}4317' ]]; then ok "#14 AC2 the collector admits the proxy on 4317 only"
else bad "#14 AC2 the collector's ingress rule for the proxy is 4317 only: got '$got'"; fi

# AC6 (VM and e2e): one `fast` request without traceparent (randomSampling) -> the collector's
# exporter sends spans and fails none. Self-metrics through the API server's pod proxy (#13).
otelpod="$(k -n $O get pods -l "$OTEL_SEL" --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
metric() {
  k get --raw "/api/v1/namespaces/$O/pods/http:$otelpod:8888/proxy/metrics" 2>/dev/null |
    awk -v m="$1" -v e="exporter=\"$EXPORTER\"" 'index($0, m "{") == 1 && index($0, e) {s += $NF} END {print s + 0}'
}
if ! smoke_full; then echo "SKIP #14 AC6 a fast request raises $EXPORTER sent spans (waits for the counters; AC3 reads the trace back; nightly: SMOKE_FULL=1)"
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
  if [[ "$(code "$out")" != 200 ]] && ! strict; then echo "SKIP #14 AC6 a fast request raises $EXPORTER sent spans (request failed: $(code "$out"))"
  elif [[ "$(code "$out")" == 200 && "$sent" -gt "$sent0" && "$failed" == "$failed0" ]]; then
    ok "#14 AC6 after one fast request, $EXPORTER sent spans $sent0 -> $sent, send_failed stays $failed"
  else bad "#14 AC6 after one fast request ($(code "$out")), $EXPORTER sent spans rise and send_failed doesn't: sent $sent0 -> $sent, failed $failed0 -> $failed"; fi
fi

if [[ "${LAB_ENV:-}" != e2e ]]; then
  for a in "AC1 a missing ReferenceGrant stops the traces" "AC3 the trace has the LLM span" "AC4 no prompt or reply text in the trace" "AC5 a failed-over request's span names the model that served it"; do
    echo "SKIP #14 ${a%% *} ${a#* } (e2e: reads the Jaeger stand-in; the VM checks AC6)"
  done
else
  # AC3: coder with our traceparent; the trace has one LLM span with alias, provider model,
  # tokens (the mock's usage: 3 in, 2 out) and a duration. #11 may have evicted gemini-flash, so
  # the expected provider model comes from the reply.
  TID="$(hex 16)" SID="$(hex 8)" CANARY="canary-$(hex 16)"
  out="$(tchat coder "$TID" "$SID" "Contoso smoke $CANARY: reply with one word")"
  reply="$(content "$out")"; pm="$(provider_model "$reply")"
  trace="$(jtrace "$TID")"; span="$(llmspan "$trace" "$SID")"
  read -r svc parent alias prov model tin tout dur <<<"$(head -1 <<<"$span")"
  ac3=0
  if [[ "$(code "$out")" != 200 || -z "$pm" ]]; then bad "#14 AC3 coder request with a traceparent: $(code "$out") '$reply'"
  elif [[ "$svc $parent $alias $prov $model $tin $tout" == "lab-gateway parent=true coder gcp.gemini $pm 3 2" ]] && ((dur > 0)); then
    ok "#14 AC3 trace $TID: service lab-gateway, agw.ai.original_model=coder, gen_ai.request.model=$pm, tokens in 3 / out 2, ${dur} µs"; ac3=1
  else bad "#14 AC3 trace $TID has the LLM span (want lab-gateway parent=true coder gcp.gemini $pm 3 2 >0): '$(head -1 <<<"$span")'"; fi

  # AC4: neither the canary, nor the reply text, nor the fake provider key is anywhere in that
  # trace (span tags, events, process). Control: AC3 found the trace in this run.
  if ((ac3 == 0)); then echo "SKIP #14 AC4 no prompt or reply text in the trace (control: AC3 found no trace)"
  else
    leaks=""
    for s in "$CANARY" "$reply" AIza-fake-e2e; do grep -qF -- "$s" <<<"$trace" && leaks+=" '$s'"; done
    if [[ -z "$leaks" ]]; then ok "#14 AC4 the trace holds neither the prompt's canary, the reply text '$reply' nor the provider key"
    else bad "#14 AC4 the trace contains:$leaks"; fi
    # #183 AC1: the model span says who called by the token's sub (rovo-mcp smoke: MCP span, AC2).
    ct_refresh
    sub="$(python3 -c 'import base64, json, sys
p = sys.argv[1].split(".")[1]; print(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))).get("sub", ""))' "$CT_TOKEN" 2>/dev/null)"
    who="$(python3 -c 'import json, sys
t = json.loads(sys.argv[1])["data"][0]; tags = lambda s: {x["key"]: x["value"] for x in s.get("tags", [])}
print(*[tags(s).get("enduser.pseudo.id", "-") for s in t["spans"] if "gen_ai.request.model" in tags(s)])' "$trace" 2>/dev/null)"
    if [[ -n "$sub" && "$who" == "$sub" ]]; then ok "#183 AC1 the model span carries enduser.pseudo.id = the token's sub"
    else bad "#183 AC1 the model span carries enduser.pseudo.id = the token's sub: got '$who'"; fi
  fi

  # AC5: fast with groq-gpt-oss-20b at 429 fails over to groq-qwen-27b; the LLM span names the
  # model that served it, and its upstream attempts are 429 then 200. (fast, not coder: #11
  # already took gemini-flash out of service for 30 s.)
  out="$(CHAT_TRIES=1 chat fast)"
  if [[ "$(content "$out")" != "mock groq-gpt-oss-20b" ]]; then
    echo "SKIP #14 AC5 a failed-over request's span names the model that served it (control: fast isn't on groq-gpt-oss-20b: $(code "$out") '$(content "$out")')"
  else
    mock 'touch /tmp/429-groq-gpt-oss-20b'
    TID="$(hex 16)" SID="$(hex 8)"
    out="$(tchat fast "$TID" "$SID" "Reply with one word: ok")"
    mock 'rm -f /tmp/429-groq-gpt-oss-20b'
    span="$(llmspan "$(jtrace "$TID")" "$SID")"
    if [[ "$(code "$out") $(content "$out")" == "200 mock groq-qwen-27b" && "$(head -1 <<<"$span")" == "lab-gateway parent=true fast groq qwen/qwen3.8-27b "* \
      && "$(tail -1 <<<"$span")" == "attempts 429 200" ]]; then
      ok "#14 AC5 trace $TID: fast failed over, gen_ai.request.model=qwen/qwen3.8-27b, upstream attempts 429 then 200"
    else bad "#14 AC5 failed-over fast request: $(code "$out") '$(content "$out")', span '$(tr '\n' ' ' <<<"$span")'"; fi
  fi

  # AC1 (e2e): the grant is enforced. Without it a traced request leaves no trace; with it back,
  # one does (the control). The policy reports Accepted=True either way (README → Tracing).
  if ((ac3 == 0)); then echo "SKIP #14 AC1 a missing ReferenceGrant stops the traces (control: AC3 found no trace)"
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
    if [[ -z "$back" ]]; then bad "#14 AC1 with the ReferenceGrant restored, traces arrive again: none after 6 requests"
    elif [[ "$neg" != 200 ]]; then bad "#14 AC1 without the ReferenceGrant a traced request leaves no trace: the request itself failed ($neg)"
    elif [[ "$gone" == none:* ]]; then ok "#14 AC1 without the ReferenceGrant a traced request leaves no trace; with it back, traces arrive"
    else bad "#14 AC1 without the ReferenceGrant a traced request leaves no trace: got '$gone'"; fi
  fi
fi

# ---------------------------------------------------------------- #71 metrics
# The collector scrapes the proxy's /metrics through Service lab-gateway-metrics:15020 every 30 s
# and exports the points in its metrics pipeline: to Grafana Cloud on the VM, to a debug exporter
# in e2e (values-e2e.yaml; the Jaeger stand-in stores traces only).
MEXP=otlp_http/grafana; [[ "${LAB_ENV:-}" == e2e ]] && MEXP=debug
MSVC=lab-gateway-metrics
TARGET=$MSVC.$P.svc.cluster.local:15020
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

# AC1: one static scrape job every 30 s (no service discovery, so no RBAC), in the metrics
# pipeline; Service lab-gateway-metrics exposes the proxy's metrics port 15020.
got="$(python3 -c '
import json, sys
c = json.loads(sys.argv[1])["config"]
jobs = c["receivers"]["prometheus"]["config"]["scrape_configs"]
sd = sorted(k for j in jobs for k in j if k.endswith("_sd_configs"))
print(len(jobs), *(jobs[0].get(k) for k in ("job_name", "scrape_interval")),
      ",".join(t for s in jobs[0].get("static_configs", []) for t in s["targets"]), "sd=" + ",".join(sd),
      "pipeline=" + ",".join(c["service"]["pipelines"]["metrics"]["receivers"]))' "$cvals" 2>&1 | tail -1)"
if [[ "$got" == "1 agentgateway 30s $TARGET sd= pipeline=otlp,prometheus" ]]; then
  ok "#71 AC1 the collector scrapes $TARGET every 30 s (static, no service discovery), metrics pipeline"
elif [[ -z "$cvals" ]]; then echo "SKIP #71 AC1 scrape job from the collector's Helm values ($SMOKE_NO_HELM)"
else bad "#71 AC1 one static scrape job every 30s to $TARGET in the metrics pipeline: got '$got'"; fi
got="$(k -n $P get service $MSVC -o jsonpath='{.spec.type} {.spec.ports[*].port}->{.spec.ports[*].targetPort}' 2>&1)"
eps="$(k -n $P get endpointslices -l kubernetes.io/service-name=$MSVC -o jsonpath='{.items[*].endpoints[*].addresses[*]}' 2>&1 | tr ' ' '\n' | sort | xargs)"
if [[ "$got" == "ClusterIP 15020->15020" && -n "$eps" && "$eps" == "$proxy_ips" ]]; then
  ok "#71 AC1 Service $MSVC is ClusterIP 15020 -> the proxy pods' metrics port ($eps)"
else bad "#71 AC1 Service $MSVC is ClusterIP 15020 -> proxy pods: got '$got', endpoints '$eps' (proxy pods '$proxy_ips')"; fi

# AC2: one coder request raises the proxy's request series for backend platform/coder and the
# token-usage series of the provider model that served it; then the collector's next scrape
# raises otelcol_receiver_accepted_metric_points{receiver="prometheus"}.
# AC3: then the metrics exporter's sent counter rises; on the VM its failed counter doesn't.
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
if [[ "$(code "$out")" != 200 ]] && ! strict; then echo "SKIP #71 AC2 a coder request shows up in the proxy's metrics (request failed: $(code "$out"))"
elif [[ "$(code "$out")" == 200 ]] && ((req1 > req0)) && [[ -n "$rose" && (-z "$want_model" || " $rose " == *" $want_model "*) ]]; then
  ok "#71 AC2 after one coder request: agentgateway_requests_total{backend=\"platform/coder\"} $req0 -> $req1, token usage rose for gen_ai_request_model=$rose"
else bad "#71 AC2 a coder request ($(code "$out")) raises requests_total{backend=platform/coder} ($req0 -> $req1) and the token usage of '${want_model:-its model}' (rose: '$rose')"; fi
acc="$acc0"
for _ in $(seq 1 16); do # up to 80 s: the next 30 s scrape, plus the receiver's start-up jitter
  acc="$(selfm otelcol_receiver_accepted_metric_points 'receiver="prometheus"')"
  [[ "$acc" -gt "$acc0" ]] && break
  sleep 5
done
scraped=0
if [[ "$acc" -gt "$acc0" ]]; then ok "#71 AC2 the collector's scrape accepted points: otelcol_receiver_accepted_metric_points{receiver=\"prometheus\"} $acc0 -> $acc"; scraped=1
else bad "#71 AC2 otelcol_receiver_accepted_metric_points{receiver=\"prometheus\"} rises within 80 s: stays $acc"; fi
sent="$sent0" failed="$failed0"
for _ in $(seq 1 10); do
  sent="$(selfm otelcol_exporter_sent_metric_points "exporter=\"$MEXP\"")"
  failed="$(selfm otelcol_exporter_send_failed_metric_points "exporter=\"$MEXP\"")"
  [[ "$sent" -gt "$sent0" || "$failed" -gt "$failed0" ]] && break
  sleep 3
done
if ((scraped == 0)); then echo "SKIP #71 AC3 $MEXP exports the scraped points (control: no scrape accepted)"
elif [[ "$sent" -gt "$sent0" && "$failed" == "$failed0" ]]; then
  ok "#71 AC3 $MEXP sent metric points $sent0 -> $sent, send_failed stays $failed"
else bad "#71 AC3 $MEXP sent metric points rise and send_failed doesn't: sent $sent0 -> $sent, failed $failed0 -> $failed"; fi

# AC4: at most 1000 series from the gateway: the samples on /metrics minus the metric names the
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
  ok "#71 AC4 $kept series kept from the gateway (<= 1000; $raw on /metrics, $nrules drop rules)"
elif [[ -z "$cvals" ]]; then echo "SKIP #71 AC4 series count against the Helm values' drop rules ($SMOKE_NO_HELM)"
else bad "#71 AC4 at most 1000 series kept from the gateway: got '$got'"; fi

# AC5: only the collector reaches the metrics port. The proxy admits 15020 from the collector
# only; the collector's egress allows it. Control: the collector's scrape worked above.
got="$(k -n $P get networkpolicy lab-gateway-proxy -o jsonpath='{range .spec.ingress[*]}{.from[*].namespaceSelector.matchLabels}{.from[*].podSelector.matchLabels}{.ports[*].port}{"\n"}{end}' 2>&1 | grep 15020)"
eg="$(k -n $O get networkpolicy otel-collector -o jsonpath='{range .spec.egress[*]}{.to[*].namespaceSelector.matchLabels}{.to[*].podSelector.matchLabels}{.ports[*].port}{"\n"}{end}' 2>&1 | grep 15020)"
if [[ "$got" == '{"kubernetes.io/metadata.name":"observability"}{"lab.ai/otel-collector":"true"}15020' &&
  "$eg" == '{"kubernetes.io/metadata.name":"platform"}{"gateway.networking.k8s.io/gateway-name":"lab-gateway"}15020' ]]; then
  ok "#71 AC5 the proxy admits 15020 from the collector only, and the collector may send there"
else bad "#71 AC5 proxy ingress on 15020 from the collector only, collector egress to it: got '$got' / '$eg'"; fi
if ((scraped == 0)); then echo "SKIP #71 AC5 an unlabelled platform pod can't reach the metrics port (control: the scrape failed)"
elif [[ "$(tcp $P smoke-none $MSVC.$P.svc 15020)" == CLOSED ]]; then
  ok "#71 AC5 an unlabelled platform pod can't reach the metrics port (the collector's scrape works)"
else bad "#71 AC5 an unlabelled platform pod can't reach the metrics port: it connected"; fi
if [[ "${LAB_ENV:-}" != e2e ]]; then echo "SKIP #71 AC5 proxy ingress rejects unlabelled pods on 15020 whose egress allows it (e2e helper policy)"
elif ((scraped == 0)); then echo "SKIP #71 AC5 proxy ingress rejects unlabelled pods on 15020 whose egress allows it (control: the scrape failed)"
elif [[ "$(tcp $P smoke-egress-ctl $MSVC.$P.svc 15020)" == CLOSED ]]; then
  ok "#71 AC5 proxy ingress rejects an unlabelled pod on 15020 whose egress allows it"
else bad "#71 AC5 proxy ingress rejects an unlabelled pod on 15020 whose egress allows it: it connected"; fi

# AC8: a second install.sh changes nothing (objects keep their generation, pods keep their UIDs).
# e2e only: on the VM smoke.sh stays read-only (no extra Helm revision per deploy).
snap() {
  k -n $P get deployment/agentgateway deployment/lab-gateway agentgatewayparameters/lab-gateway gateway/lab-gateway \
    networkpolicy/agentgateway-controller networkpolicy/lab-gateway-proxy networkpolicy/lab-gateway-clients \
    networkpolicy/lab-gateway-nodeport service/lab-gateway-nodeport service/lab-gateway-metrics \
    deployment/llm-mock agentgatewaymodel/coder agentgatewaymodel/fast agentgatewaymodel/judge \
    agentgatewaymodel/groq-gpt-oss-20b agentgatewaymodel/groq-gpt-oss-120b agentgatewaymodel/gemini-flash \
    agentgatewaymodel/openrouter-gemma agentgatewaymodel/groq-qwen-27b \
    agentgatewaymodel/gemini-flash-lite agentgatewaypolicy/lab-gateway-retry agentgatewaypolicy/lab-gateway-timeout \
    agentgatewaypolicy/lab-gateway-tracing \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name}={.metadata.generation} {end}' 2>&1
  k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" -o jsonpath='{.items[*].metadata.uid}' 2>&1
  k -n $P get pods -l "$PROXY_SEL" -o jsonpath=' {.items[*].metadata.uid}' 2>&1
}
if [[ "${LAB_ENV:-}" != e2e ]]; then
  echo "SKIP #10 AC8 a second install.sh changes nothing (checked in e2e; smoke is read-only on the VM)"
elif before="$(snap)"; ! out="$(./install.sh 2>&1)"; then bad "#10 AC8 a second install.sh changes nothing: install failed: $(tail -3 <<<"$out")"
elif after="$(snap)"; [[ "$before" == "$after" ]]; then ok "#10 AC8 a second install.sh changes nothing"
else bad "#10 AC8 a second install.sh changes nothing: before '$before', after '$after'"; fi

# #139 AC1/AC2/AC7: Flux applies this component; its objects are Ready at the current revision,
# and the Kustomization's health checks are exactly what install.sh used to wait for.
hc="$(k -n flux-system get kustomization agentgateway -o jsonpath='{range .spec.healthChecks[*]}{.kind}/{.namespace}/{.name} {end}' 2>&1)"
want="HelmRelease/flux-system/agentgateway GatewayClass//agentgateway Gateway/platform/lab-gateway Deployment/platform/lab-gateway "
# kstatus calls a GatewayClass/Gateway Current at once: the exprs must ask for Accepted/Programmed.
ex="$(k -n flux-system get kustomization agentgateway -o jsonpath='{range .spec.healthCheckExprs[*]}{.kind}:{.current};{end}' 2>&1)"
if [[ "$hc" == "$want" && "$ex" == *"GatewayClass:"*"'Accepted' && c.status == 'True'"*";Gateway:"*"'Programmed' && c.status == 'True'"* ]]; then
  ok "#139 AC2 Kustomization agentgateway health-checks the controller release, GatewayClass Accepted, Gateway Programmed and proxy Deployment"
else bad "#139 AC2 Kustomization agentgateway health-checks the controller release, GatewayClass Accepted, Gateway Programmed and proxy Deployment: '$hc' exprs '$ex'"; fi
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/agentgateway || fail=1

exit $fail
