#!/usr/bin/env bash
# #88 AC1-AC9: Open WebUI (hosted chat) + SearXNG (its web search) in agents (ADR 0018).
# The API checks run from a probe labelled lab.ai/chat-client=true, the way oauth2-proxy (#82) will
# call it, and sign in with X-Forwarded-Email as the admin owner@lab.xmunoz.dev (created at start;
# on the VM that is the owner's own account, so the smoke deletes the chat it creates).
# e2e only: a second user (pending), the Jaeger trace, private-IP and ingress helper probes.
# #22: Open WebUI calls lab-gateway's keyed listener chat; other pods can't, a wrong key gets 401.
# AC8: a real web search (required on the VM; in e2e only if the host has internet).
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
OW_IMAGE=ghcr.io/open-webui/open-webui:v0.13.3-slim@sha256:8faf917243afee55e042b10ddc08ed6ae6fa9c62522c7e14d81e7cf2922325ae
OW_VERSION=0.13.3
SX_IMAGE=searxng/searxng:2026.11.9-57ff753ad@sha256:287af61f1a13e86d02974fcde91a3413a9945788de38b61ffbc491d81a19bcc2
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
  # #22: may send to listener chat (e2e policy) and carries Open WebUI's gateway label.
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
envof() { k -n $A get deployment "$1" -o jsonpath="{.spec.template.spec.containers[0].env[?(@.name==\"$2\")].value}" 2>&1; }

# ---------------------------------------------------------------- AC1 deployment, image, secret
got="$(k -n $A get deployment open-webui -o jsonpath='{range .status.conditions[*]}{.type}={.status} {end}' 2>&1)"
img="$(k -n $A get pods -l app=open-webui -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1)"
if [[ " $got" == *" Available=True "* && "$img" == "$OW_IMAGE" ]]; then ok "#88 AC1 Deployment open-webui is Available and runs $OW_IMAGE"
else bad "#88 AC1 Deployment open-webui is Available and runs $OW_IMAGE: $got / '$img'"; fi
got="$(k -n $A get deployment open-webui -o jsonpath='{.spec.template.spec.containers[0].ports[0].containerPort} {.spec.template.spec.containers[0].env[?(@.name=="WEBUI_SECRET_KEY")].valueFrom.secretKeyRef.name}/{.spec.template.spec.containers[0].env[?(@.name=="WEBUI_SECRET_KEY")].valueFrom.secretKeyRef.key}' 2>&1)"
svc="$(k -n $A get service open-webui -o jsonpath='{.spec.type} {.spec.ports[0].port}' 2>&1)"
if [[ "$got" == "8080 open-webui/secret-key" && "$svc" == "ClusterIP 8080" ]]; then
  ok "#88 AC1 listens on 8080 behind ClusterIP Service open-webui; WEBUI_SECRET_KEY from Secret open-webui/secret-key"
else bad "#88 AC1 port 8080, Service open-webui, WEBUI_SECRET_KEY from open-webui/secret-key: got '$got' / '$svc'"; fi
out="$(api GET /api/config)"
v="$(py 'd["version"]' <<<"$out")"
if [[ "$(code "$out")" == 200 && "$v" == "$OW_VERSION" ]]; then ok "#88 AC1 /api/config reports version $v"
else bad "#88 AC1 /api/config reports version $OW_VERSION: $(code "$out") '$v'"; fi

# ---------------------------------------------------------------- AC4 trusted-header auth
# Before any other API check: every later one needs the admin's token.
out="$(api POST /api/v1/auths/signin "" '{"email":"","password":""}')"
m="$(api GET /api/models)"
c="$(api GET /api/v1/chats/)"
if [[ "$(code "$out")" == 400 && "$(code "$m")" == 401 && "$(code "$c")" == 401 ]]; then
  ok "#88 AC4 without the header: sign-in 400, /api/models 401, /api/v1/chats/ 401"
else bad "#88 AC4 without the header: sign-in 400, /api/models 401, chats 401: got $(code "$out") $(code "$m") $(code "$c")"; fi
read -r role TOKEN rest <<<"$(signin "$ADMIN")"
if [[ "$role" == admin ]]; then ok "#88 AC4 X-Forwarded-Email $ADMIN gets a session as admin"
else bad "#88 AC4 X-Forwarded-Email $ADMIN gets a session as admin: got '$role' $rest"; TOKEN=""; fi
got="$(envof open-webui DEFAULT_USER_ROLE) $(envof open-webui WEBUI_ADMIN_EMAIL) [$(envof open-webui WEBUI_AUTH_TRUSTED_ROLE_HEADER)]"
if [[ "$got" == "pending $ADMIN []" ]]; then ok "#88 AC4 new users default to pending; the admin is $ADMIN; no role header"
else bad "#88 AC4 DEFAULT_USER_ROLE=pending, WEBUI_ADMIN_EMAIL=$ADMIN, no role header: got '$got'"; fi
if ! e2e; then echo "SKIP #88 AC4 a second user is pending (e2e only: no extra users on the VM)"
else
  read -r role2 tok2 rest <<<"$(signin "smoke-user@contoso.example")"
  m2="$(api GET /api/models "$tok2")"
  if [[ "$role2" == pending && "$(code "$m2")" == 401 ]]; then ok "#88 AC4 a second user is pending and can't list models (401)"
  else bad "#88 AC4 a second user is pending and can't list models: '$role2' $rest, models $(code "$m2")"; fi
fi
if [[ -z "$TOKEN" ]]; then echo "SKIP #88 AC4 a token doesn't work under another user's header (no admin token)"
else
  m="$(api GET /api/models "$TOKEN" "" "someone-else@contoso.example")"
  if [[ "$(code "$m")" == 401 ]]; then ok "#88 AC4 the admin's token is refused under another user's header (401)"
  else bad "#88 AC4 the admin's token is refused under another user's header: $(code "$m")"; fi
fi

# ---------------------------------------------------------------- AC2 models via lab-gateway
got="$(envof open-webui ENABLE_OLLAMA_API) $(envof open-webui OPENAI_API_BASE_URLS)"
if [[ "$got" == "false $GWURL" ]]; then ok "#88 AC2 Ollama off; the only OpenAI connection is $GWURL"
else bad "#88 AC2 Ollama off and OPENAI_API_BASE_URLS=$GWURL: got '$got'"; fi
m="$(api GET /api/models "$TOKEN")"
ids="$(py '" ".join(sorted(x["id"] for x in d["data"]))' <<<"$m")"
dm="$(api GET /api/config "$TOKEN" | py 'd["default_models"]')"
if [[ "$(code "$m")" == 200 && "$ids" == "coder fast judge" && "$dm" == coder ]]; then
  ok "#88 AC2 models are exactly coder fast judge; default coder"
else bad "#88 AC2 models exactly coder fast judge, default coder: $(code "$m") '$ids', default '$dm'"; fi
t0="$(date +%s)"
out="$(api POST /api/chat/completions "$TOKEN" '{"model":"fast","stream":false,"messages":[{"role":"user","content":"Reply with one word: ok"}]}')"
reply="$(py '" ".join((d["choices"][0]["message"]["content"] or "").split())[:80]' <<<"$out")"
chat_ok=0
if [[ "$(code "$out")" == 200 ]] && { if e2e; then [[ "$reply" == "mock groq-"* ]]; else [[ -n "$reply" && "$reply" != "<"* ]]; fi; }; then
  ok "#88 AC2 a chat on fast through Open WebUI gets '$reply'"; chat_ok=1
else bad "#88 AC2 a chat on fast through Open WebUI: $(code "$out") '$reply' $(brief "$out")"; fi
if ! e2e; then echo "SKIP #88 AC2 the gateway traced the chat (e2e reads Jaeger; on the VM see Grafana, #84)"
elif ((chat_ok == 0)); then echo "SKIP #88 AC2 the gateway traced the chat (control: the chat failed)"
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
  if [[ -n "$found" ]]; then ok "#88 AC2 Jaeger has the gateway trace $found (alias fast, client $ip)"
  else bad "#88 AC2 Jaeger has a lab-gateway trace for fast from Open WebUI ($ip): none found"; fi
fi

# ---------------------------------------------------------------- AC3 features off, search on
cfg="$(api GET /api/config "$TOKEN")"
want_off=(enable_code_execution enable_code_interpreter enable_direct_connections enable_community_sharing enable_image_generation enable_signup enable_login_form enable_version_update_check enable_plugins enable_tools enable_functions enable_memories enable_automations enable_api_keys)
feat="$(sed '$d' <<<"$cfg" | python3 -c 'import json, sys
try: f = json.loads(sys.stdin.read())["features"]
except Exception: f = {}
print(" ".join("%s=%s" % (k, str(f.get(k)).lower()) for k in sys.argv[1:]))' "${want_off[@]}" enable_web_search auth_trusted_header)"
want="$(for f in "${want_off[@]}"; do printf '%s=false ' "$f"; done)enable_web_search=true auth_trusted_header=true"
if [[ "$feat" == "$want" ]]; then ok "#88 AC3 /api/config: code execution, interpreter, direct connections, sharing, images, signup, login form, update check, plugins/tools/functions, memories, automations, API keys off; web search and trusted header on"
else bad "#88 AC3 /api/config features: want '$want', got '$feat'"; fi
got=""
for v in OFFLINE_MODE SCARF_NO_ANALYTICS DO_NOT_TRACK ANONYMIZED_TELEMETRY ENABLE_PERSISTENT_CONFIG WEB_SEARCH_ENGINE \
  BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL BYPASS_WEB_SEARCH_WEB_LOADER BYPASS_EMBEDDING_AND_RETRIEVAL SEARXNG_QUERY_URL; do
  got+="$v=$(envof open-webui "$v") "
done
want="OFFLINE_MODE=true SCARF_NO_ANALYTICS=true DO_NOT_TRACK=true ANONYMIZED_TELEMETRY=false ENABLE_PERSISTENT_CONFIG=false WEB_SEARCH_ENGINE=searxng BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL=true BYPASS_WEB_SEARCH_WEB_LOADER=true BYPASS_EMBEDDING_AND_RETRIEVAL=true SEARXNG_QUERY_URL=http://searxng:8080/search?q=<query> "
if [[ "$got" == "$want" ]]; then ok "#88 AC3 offline, no telemetry, env-only config, search via SearXNG without embeddings or loader"
else bad "#88 AC3 env: want '$want', got '$got'"; fi

# ---------------------------------------------------------------- AC5 history on a PVC
got="$(k -n $A get pvc open-webui-data -o jsonpath='{.status.phase} {.spec.storageClassName} {.spec.resources.requests.storage} {.spec.accessModes[*]}' 2>&1)"
st="$(k -n $A get deployment open-webui -o jsonpath='{.spec.strategy.type} {.spec.template.spec.volumes[?(@.name=="data")].persistentVolumeClaim.claimName}' 2>&1)"
if [[ "$got" == "Bound local-path 1Gi ReadWriteOnce" && "$st" == "Recreate open-webui-data" ]]; then
  ok "#88 AC5 PVC open-webui-data is Bound, local-path, 1Gi RWO; strategy Recreate"
else bad "#88 AC5 PVC Bound local-path 1Gi RWO and strategy Recreate: got '$got' / '$st'"; fi
title="smoke-$(od -An -tx1 -N4 /dev/urandom | tr -d ' \n')"
out="$(api POST /api/v1/chats/new "$TOKEN" '{"chat":{"title":"'"$title"'","messages":[]}}')"
CHAT_ID="$(py 'd["id"]' <<<"$out")"
if [[ "$(code "$out")" != 200 || -z "$CHAT_ID" || "$CHAT_ID" == "<"* ]]; then
  bad "#88 AC5 a chat survives a restart: creating it failed: $(code "$out") $(brief "$out")"; CHAT_ID=""
else
  # Delete the pod (Recreate: the ReplicaSet starts a new one on the same PVC) rather than
  # `rollout restart`, which patches the Deployment: the VM verify identity may only touch pods (#142).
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
    ok "#88 AC5 chat '$title' is still listed after its pod is replaced"
  else bad "#88 AC5 chat '$title' is still listed after its pod is replaced: $(code "$list") $(brief "$list")"; fi
fi

# ---------------------------------------------------------------- AC6 + AC9 pod hardening
# harden <deployment> <uid>: the hardening fields, then the Secrets it references, then its emptyDirs.
harden() {
  k -n $A get deployment "$1" -o jsonpath='{.spec.template.spec.securityContext.runAsNonRoot} {.spec.template.spec.securityContext.runAsUser} {.spec.template.spec.securityContext.seccompProfile.type} {.spec.template.spec.automountServiceAccountToken} {range .spec.template.spec.containers[*]}{.securityContext.allowPrivilegeEscalation} {.securityContext.readOnlyRootFilesystem} {.securityContext.capabilities.drop[*]} {.resources.requests.cpu}/{.resources.requests.memory}/{.resources.limits.cpu}/{.resources.limits.memory}{end}' 2>&1
}
refs() {
  k -n $A get deployment "$1" -o jsonpath='{range .spec.template.spec.containers[*]}{range .env[*]}{.valueFrom.secretKeyRef.name} {end}{range .envFrom[*]}{.secretRef.name} {end}{end}{range .spec.template.spec.volumes[*]}{.secret.secretName} {.projected.sources[*].secret.name} {end}' 2>&1 | tr -s ' ' '\n' | sort -u | tr '\n' ' '
}
empties() { k -n $A get deployment "$1" -o jsonpath='{range .spec.template.spec.volumes[*]}{.name}={.emptyDir}{"\n"}{end}' 2>&1 | awk -F= '$2 != "" {print $1}' | sort | tr '\n' ' '; }
got="$(harden open-webui)"
if [[ "$got" =~ ^true\ 65534\ RuntimeDefault\ false\ false\ true\ ALL\ [0-9]+m?/[0-9]+Mi/[0-9]+m?/[0-9]+Mi$ ]]; then
  ok "#88 AC6 open-webui: non-root 65534, seccomp RuntimeDefault, no SA token, no privilege escalation, read-only root, drop ALL, requests and limits ($got)"
else bad "#88 AC6 open-webui hardening: got '$got'"; fi
got="$(refs open-webui)|$(empties open-webui)"
if [[ "$got" == " lab-gateway-chat-key open-webui |static tmp " ]]; then ok "#88 AC6 open-webui references only Secrets open-webui and lab-gateway-chat-key; emptyDirs only static and tmp"
else bad "#88 AC6 only Secrets open-webui and lab-gateway-chat-key, emptyDirs static and tmp: got '$got'"; fi
got="$(k -n $A get deployment searxng -o jsonpath='{range .status.conditions[*]}{.type}={.status} {end}' 2>&1)"
img="$(k -n $A get pods -l app=searxng -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1)"
if [[ " $got" == *" Available=True "* && "$img" == "$SX_IMAGE" ]]; then ok "#88 AC9 Deployment searxng is Available and runs $SX_IMAGE"
else bad "#88 AC9 Deployment searxng is Available and runs $SX_IMAGE: $got / '$img'"; fi
got="$(harden searxng)"
mnt="$(k -n $A get deployment searxng -o jsonpath='{.spec.template.spec.containers[0].volumeMounts[?(@.name=="settings")].mountPath} {.spec.template.spec.containers[0].volumeMounts[?(@.name=="settings")].readOnly} {.spec.template.spec.volumes[?(@.name=="settings")].configMap.name}' 2>&1)"
if [[ "$got" =~ ^true\ 977\ RuntimeDefault\ false\ false\ true\ ALL\ [0-9]+m?/[0-9]+Mi/[0-9]+m?/[0-9]+Mi$ && "$mnt" == "/etc/searxng true searxng-settings-"* && "$(refs searxng)" == " " ]]; then
  ok "#88 AC9 searxng: hardened like AC6 (uid 977), settings from read-only ConfigMap ${mnt##* }, no Secrets"
else bad "#88 AC9 searxng hardening, read-only settings ConfigMap, no Secrets: got '$got' / '$mnt' / secrets '$(refs searxng)'"; fi
sxset="$(k -n $A exec deploy/searxng -- cat /etc/searxng/settings.yml 2>&1)"
miss=""
for want in "limiter: false" "image_proxy: false" "public_instance: false" "formats: [html, json]"; do grep -qF "$want" <<<"$sxset" || miss+=" '$want'"; done
if [[ -z "$miss" ]]; then ok "#88 AC9 SearXNG's mounted settings.yml: limiter, image proxy and public instance off, JSON format on"
else bad "#88 AC9 SearXNG's mounted settings.yml lacks:$miss"; fi
sx="$(k -n $A exec deploy/open-webui -- python3 -c 'import json, urllib.request
r = urllib.request.urlopen("http://searxng:8080/search?q=kubernetes&format=json", timeout=30)
d = json.load(r); print("json", type(d.get("results")).__name__, len(d["results"]))' 2>&1 | tail -1)"
if [[ "$sx" == "json list "* ]]; then ok "#88 AC9 SearXNG answers JSON to Open WebUI's pod ($sx results)"
else bad "#88 AC9 SearXNG answers JSON to Open WebUI's pod: $sx"; fi

# ---------------------------------------------------------------- AC7 NetworkPolicies
node="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}' 2>/dev/null)"
gw="$(ptcp open-webui lab-gateway.$P.svc 8080)"
sxc="$(ptcp open-webui searxng 8080)"
if [[ "$gw" == OPEN && "$sxc" == OPEN ]]; then ok "#88 AC7 Open WebUI reaches lab-gateway:8080 (chat) and searxng:8080"
else bad "#88 AC7 Open WebUI reaches lab-gateway:8080 ($gw) and searxng:8080 ($sxc)"; fi
if [[ "$gw" != OPEN ]]; then echo "SKIP #88 AC7 Open WebUI can't reach the node, the API server or other namespaces (control failed)"
else
  open=""
  for t in "$node 6443" "$node 10250" "kubernetes.default.svc 443" "otel-collector.observability.svc 4317"; do
    [[ "$(ptcp open-webui "${t% *}" "${t#* }")" == OPEN ]] && open+=" $t"
  done
  # Keycloak and its Postgres (#79) once deployed: every Service port in identity.
  idsvc="$(k -n identity get services -o jsonpath='{range .items[*]}{.metadata.name}.identity.svc {.spec.ports[0].port}{"\n"}{end}' 2>/dev/null)"
  while read -r h p; do [[ -n "$h" && "$(ptcp open-webui "$h" "$p")" == OPEN ]] && open+=" $h:$p"; done <<<"$idsvc"
  if [[ -z "$open" ]]; then ok "#88 AC7 Open WebUI can't reach the node (6443, 10250), the API server, the collector${idsvc:+ or identity ($(wc -l <<<"$idsvc") Services)}"
  else bad "#88 AC7 Open WebUI can't reach the node, API server, collector or identity: open$open"; fi
  [[ -z "$idsvc" ]] && echo "SKIP #88 AC7 Open WebUI can't reach Keycloak or Postgres (nothing in identity yet, #79)"
fi
pub="$(ptcp searxng 1.1.1.1 443)"
if [[ "$pub" == OPEN ]]; then ok "#88 AC7 SearXNG reaches public 1.1.1.1:443"
elif strict; then bad "#88 AC7 SearXNG reaches public 1.1.1.1:443: $pub"
else echo "SKIP #88 AC7 SearXNG reaches public 1.1.1.1:443 (no direct internet here: $pub)"; fi
if [[ "$pub" != OPEN ]]; then echo "SKIP #88 AC7 Open WebUI can't reach the internet (control: SearXNG can't either)"
elif [[ "$(ptcp open-webui 1.1.1.1 443)" == CLOSED ]]; then ok "#88 AC7 Open WebUI can't reach the internet (1.1.1.1:443; SearXNG can)"
else bad "#88 AC7 Open WebUI can't reach the internet: it reached 1.1.1.1:443"; fi
if [[ "$sxc" != OPEN ]]; then echo "SKIP #88 AC7 SearXNG can't reach the node (control failed)"
elif [[ "$(ptcp searxng "$node" 10250)" == CLOSED && "$(ptcp searxng "$node" 6443)" == CLOSED && "$(ptcp searxng lab-gateway.$P.svc 8080)" == CLOSED ]]; then
  ok "#88 AC7 SearXNG can't reach the node (6443, 10250) or lab-gateway"
else bad "#88 AC7 SearXNG can't reach the node or lab-gateway: one is open"; fi
if ! e2e; then echo "SKIP #88 AC7 SearXNG can't reach a private pod IP on 443 (e2e helper policies)"
else
  tip="$(k -n $A get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  if [[ -z "$tip" || "$(tcp smoke-egress-ctl "$tip" 443)" != OPEN ]]; then
    echo "SKIP #88 AC7 SearXNG can't reach a private pod IP on 443 (control: target ${tip:-without IP} not reachable)"
  elif [[ "$(ptcp searxng "$tip" 443)" == CLOSED ]]; then ok "#88 AC7 SearXNG can't reach a private pod IP on 443 ($tip; the control pod can)"
  else bad "#88 AC7 SearXNG can't reach a private pod IP on 443: reached $tip"; fi
fi
# Ingress. Control: the labelled chat client connects. These two are egress-side facts (smoke-none
# has no egress in agents; a chat client may send to Open WebUI only). The ingress rules themselves
# are proven in e2e: smoke-egress-ctl may send to both apps, so its CLOSED is their ingress.
cc="$(tcp smoke-chat open-webui 8080)"
if [[ "$cc" != OPEN ]]; then echo "SKIP #88 AC7 an unlabelled pod has no path to Open WebUI (control: the chat client got $cc)"
elif [[ "$(tcp smoke-none open-webui 8080)" == CLOSED && "$(tcp smoke-chat searxng 8080)" == CLOSED ]]; then
  ok "#88 AC7 an unlabelled pod has no path to Open WebUI (agents default-deny); a chat client reaches it, but not SearXNG"
else bad "#88 AC7 an unlabelled pod has no path to Open WebUI, a chat client none to SearXNG: one is open"; fi
ctl=""; e2e && ctl="$(tcp smoke-egress-ctl "$(k -n $A get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)" 443)"
if ! e2e; then echo "SKIP #88 AC7 Open WebUI and SearXNG ingress reject unlabelled pods whose egress allows it (e2e helper policy)"
elif [[ "$cc" != OPEN || "$ctl" != OPEN ]]; then echo "SKIP #88 AC7 Open WebUI and SearXNG ingress reject unlabelled pods (control: chat client $cc, control pod's egress $ctl)"
elif [[ "$(tcp smoke-egress-ctl open-webui 8080)" == CLOSED && "$(tcp smoke-egress-ctl searxng 8080)" == CLOSED ]]; then
  ok "#88 AC7 Open WebUI and SearXNG ingress reject an unlabelled pod whose egress allows it (no header spoofing)"
else bad "#88 AC7 Open WebUI and SearXNG ingress reject an unlabelled pod whose egress allows it: one is open"; fi

# ---------------------------------------------------------------- #22 listener chat
# Control: AC2's chat went through chat with the right key. smoke-egress-ctl may send to the proxy
# on 8080 (e2e policy) but lacks the label, so CLOSED is the proxy's ingress rule; smoke-chat-key
# has the label and a wrong key, so 401 is the key policy.
if ! e2e; then echo "SKIP #22 only Open WebUI reaches listener chat, a wrong key gets 401 (e2e helper policies)"
elif ((chat_ok == 0)); then echo "SKIP #22 only Open WebUI reaches listener chat, a wrong key gets 401 (control: the chat failed)"
else
  un="$(tcp smoke-egress-ctl lab-gateway.$P.svc 8080)"
  wrong="not-the-chat-key"
  wk="$(k -n $A exec smoke-chat-key -- curl -sS -m 30 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $wrong" \
    -H 'content-type: application/json' -d '{"model":"fast","messages":[{"role":"user","content":"ok"}]}' "$GWURL/chat/completions" 2>&1)"
  if [[ "$un" == CLOSED ]]; then ok "#22 an unlabelled pod can't connect to listener chat (Open WebUI's chat works)"
  else bad "#22 an unlabelled pod can't connect to listener chat: $un"; fi
  if [[ "$wk" == 401 ]]; then ok "#22 a labelled pod with a wrong key gets 401 on listener chat (Open WebUI's key: 200)"
  else bad "#22 a labelled pod with a wrong key gets 401 on listener chat: '$wk'"; fi
fi

# ---------------------------------------------------------------- AC8 one web search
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
if [[ -n "$urls" && "$urls" != "<"* ]]; then ok "#88 AC8 a real web search via SearXNG returns $(wc -w <<<"$urls") result URLs (first: ${urls%% *})"
elif e2e && [[ "$(code "$out")" == 404 ]] && grep -q "No results found from web search" <<<"$out"; then
  ok "#88 AC8 Open WebUI's web search reaches SearXNG (no internet here, so 'No results found'; URLs are required on the VM)"
else bad "#88 AC8 a web search via SearXNG returns result URLs: $(code "$out") $(brief "$out")"; fi

# ---------------------------------------------------------------- #141 Flux applies it
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
FK="open-webui"
# AC2: install.sh's rollouts are the Kustomization's wait: true over both Deployments (dependsOn and
# the wait shape are flux_ready's, #138).
got="$(k -n flux-system get kustomization $FK -o json 2>/dev/null | python3 -c 'import json, sys
d = json.load(sys.stdin)
ids = {e["id"] for e in d.get("status", {}).get("inventory", {}).get("entries", [])}
miss = [n for n in ("agents_searxng_apps_Deployment", "agents_open-webui_apps_Deployment") if n not in ids]
if d["spec"].get("wait") is not True: miss.append("wait: true")
print("ok" if not miss else "missing: " + " ".join(miss))' 2>&1)"
if [[ "$got" == ok ]]; then ok "#141 AC2 Kustomization $FK waits for Deployments searxng and open-webui"
else bad "#141 AC2 Kustomization $FK waits for both Deployments: $got"; fi
# AC4: Flux applies whatever the Secret: the preflight is a smoke check with its own message, and
# still fails (pointing to #87) where the Secret isn't.
if ! secrets_readable agents; then echo "SKIP #141 AC4 the owner's Secrets and check-secret*.sh ($SMOKE_NO_SECRETS)"
else
  if out="$(./check-secret.sh agents 2>&1)"; then ok "#141 AC4 the owner's Secret is present in agents ($out)"
  else bad "#141 AC4 the owner's Secret is present in agents: $out"; fi
  if out="$(./check-secret.sh tools 2>&1)"; then bad "#141 AC4 check-secret.sh fails without the Secret: passed in tools"
  elif ! grep -q '#87' <<<"$out"; then bad "#141 AC4 check-secret.sh fails without the Secret: message doesn't point to #87: $out"
  else ok "#141 AC4 check-secret.sh fails without the Secret and points to #87 (control: agents)"; fi
fi
# AC7: chat history survives a commit that drops the PVC: Flux never prunes it.
got="$(k -n agents get pvc open-webui-data -o jsonpath='{.metadata.annotations.kustomize\.toolkit\.fluxcd\.io/prune}' 2>&1)"
if [[ "$got" == disabled ]]; then ok "#141 AC7 PVC open-webui-data carries kustomize.toolkit.fluxcd.io/prune: disabled"
else bad "#141 AC7 PVC open-webui-data carries kustomize.toolkit.fluxcd.io/prune: disabled: got '$got'"; fi
flux_ready platform/open-webui || fail=1

exit $fail
