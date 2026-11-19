#!/usr/bin/env bash
# #88 AC1-AC9: Open WebUI (hosted chat) + SearXNG (its web search) in agents (ADR 0018).
# #202 (ADR 0026): the user signs in through the edge (oauth2-proxy: a throwaway lab-admin user with
# TOTP, platform/oauth2-proxy/browser.sh) and then to realm contoso as Marta; her Open WebUI token
# drives the API checks, which run from a probe labelled lab.ai/chat-client=true (oauth2-proxy's
# label). A chat tool turn calls lab-gateway's /mcp with her token; with her contoso session ended,
# none is sent. Smokes run on k3d only (ADR 0022).
# #22: Open WebUI calls lab-gateway's keyed listener chat; other pods can't, a wrong key gets 401.
# AC8: a real web search (required on the VM; in e2e only if the host has internet).
# The probes carry label smoke=open-webui and are deleted on exit.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
# shellcheck source=platform/oauth2-proxy/browser.sh
source ../oauth2-proxy/browser.sh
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
OW=http://open-webui:8080
NODE=smoke-ow-node # browser.sh's browser
U202=smoke-202
MARTA=marta@contoso.example
GWURL=http://lab-gateway.$P.svc.cluster.local:8080/v1
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
# Where a failed internet control must not hide a check: the VM and CI runners have direct internet.
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }
CHAT_ID=""
CHATS=()
TOKEN=""
USER_CREATED=0
OW_CID="" # client open-webui's id while its token lifespan is lowered (#202 AC2)
# kca <kcadm args>: kcadm in the Keycloak pod as the bootstrap admin, on realm contoso (as browser.sh).
kca() {
  # shellcheck disable=SC2016 # expanded by the pod's bash
  k -n identity exec deploy/keycloak -c keycloak -- bash -c '
    kc=/opt/keycloak/bin/kcadm.sh cfg=/tmp/kcadm-smoke202.config
    trap '\''rm -f "$cfg"'\'' EXIT
    KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" $kc config credentials --config "$cfg" \
      --server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" >/dev/null 2>&1
    $kc "$@" --config "$cfg" -r contoso' kca "$@" 2>&1
}
lifespan() { kca update "clients/$OW_CID" -s "attributes.\"access.token.lifespan\"=$1"; }
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  local c
  for c in "$CHAT_ID" "${CHATS[@]}"; do
    if [[ -n "$c" && -n "$TOKEN" ]]; then api DELETE "/api/v1/chats/$c" "$TOKEN" >/dev/null 2>&1; fi
  done
  if [[ -n "$OW_CID" ]]; then lifespan 600 >/dev/null 2>&1; fi
  if ((USER_CREATED)); then br_user delete "$U202" >/dev/null 2>&1; fi
  for ns in $A $SMOKE_NODE_NS; do k -n "$ns" delete pod -l smoke=open-webui --ignore-not-found --timeout=60s >/dev/null 2>&1; done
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
  k -n $SMOKE_NODE_NS run $NODE --image=$CURL_IMAGE --restart=Never --labels="smoke=open-webui,role=browser" \
    --overrides='{"spec":{"hostNetwork":true,"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$CURL_IMAGE"'","command":["sleep","900"],'"$spec"'}]}}' >/dev/null 2>&1
  k -n $SMOKE_NODE_NS wait "pod/$NODE" --for=condition=Ready --timeout=120s >/dev/null 2>&1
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
# jq-like: py <python expression over d> reads the body (all but the last line) of an api answer.
py() {
  sed '$d' | python3 -c 'import json, sys
try: d = json.loads(sys.stdin.read())
except Exception: print("<not json>"); sys.exit()
try: r = eval(sys.argv[1])
except Exception as e: r = "<" + type(e).__name__ + ">"
print(json.dumps(r) if isinstance(r, (list, dict)) else r)' "$1"
}
abrief() { sed '$d' <<<"$1" | tr '\n' ' ' | cut -c1-160; }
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

# ---------------------------------------------------------------- #202 sign-in as Marta
# Before the other API checks: they use her token. The browser is browser.sh's, on the public path.
# AC2 is the SSO-idle case (30 min): by then her stored token is due for refresh (< 5 min left), so
# Open WebUI must refresh it and can't. The smoke can't idle 30 min: it lowers client open-webui's
# lifespan to 5 min for this run (restored on exit), so every use is a refresh, as after idling.
SIGNED_IN=0
if ! e2e; then echo "SKIP #202 sign-in through oauth2-proxy and contoso (e2e only: throwaway lab-admin user)"
else
  br_init
  OW_CID="$(kca get clients -q clientId=open-webui --fields id --format csv --noquotes | tail -1)"
  MARTA_ID="$(kca get users -q username=marta -q exact=true --fields id --format csv --noquotes | tail -1)"
  [[ -n "$OW_CID" ]] && lifespan 300 >/dev/null
  MP="$(k -n identity get secret keycloak-contoso-users -o jsonpath='{.data.marta}' 2>/dev/null | base64 -d)"
  PW="Smoke-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')-202"
  step="lab-admin user"
  if [[ "$(br_user create "$U202" "$U202@contoso.example" "$PW")" == created ]]; then
    USER_CREATED=1
    br_login j-202 "$U202" "$PW"; step="lab-admin login: $BR_STEP"; r="$BR_R"
  fi
  if [[ "$BR_STEP" == home ]]; then
    step="contoso login page"
    r="$(follow j-202 "$(bc j-202 "https://$CODE/oauth/oidc/login")")"
    [[ "$(hp 'form("password") is not None and "/realms/contoso/" in form("password")["action"]' <<<"$r")" == True ]] && {
      step="contoso password"; r="$(follow j-202 "$(submit j-202 password "$r" "username=marta" "password=$MP")")"; }
    [[ "$step" == "contoso password" && "$(hp 'st == 302 and loc.startswith("https://'"$CODE"'/oauth/oidc/callback?")' <<<"$r")" == True ]] && {
      step="callback"; r="$(bc j-202 "$(hp loc <<<"$r")")"
      TOKEN="$(hp 'next((c.split(";")[0].split("=", 1)[1] for c in SC if c.startswith("token=")), "")' <<<"$r")"; }
  fi
  me="$(api GET /api/v1/auths/ "$TOKEN")"
  if [[ -n "$TOKEN" && "$(code "$me")" == 200 && "$(py 'd["email"] + " " + d["role"]' <<<"$me")" == "$MARTA user" ]]; then
    SIGNED_IN=1; ok "#202 AC1 through oauth2-proxy (lab-admin + TOTP), then realm contoso as marta: Open WebUI user $MARTA, role user"
  else bad "#202 AC1 sign-in through oauth2-proxy and contoso as marta: stopped at '$step': $(brief "$r") / me $(code "$me")"; TOKEN=""; fi
fi

# AC3: X-Forwarded-Email alone is no login (control: Marta's token gets 200 above).
m="$(api GET /api/models "" "" "$MARTA")"
me="$(api GET /api/v1/auths/ "" "" "$MARTA")"
si="$(api POST /api/v1/auths/signin "" '{"email":"","password":""}' "$MARTA")"
if ((SIGNED_IN == 0)); then echo "SKIP #202 AC3 X-Forwarded-Email alone gets 401 (control: no signed-in user)"
elif [[ "$(code "$m")" == 401 && "$(code "$me")" == 401 && "$(code "$si")" != 200 ]]; then
  ok "#202 AC3 X-Forwarded-Email alone: /api/models 401, /api/v1/auths/ 401, sign-in $(code "$si") (Marta's token: 200)"
else bad "#202 AC3 X-Forwarded-Email alone gets 401: models $(code "$m"), auths $(code "$me"), sign-in $(code "$si")"; fi

# turn <title> [message]: a chat tool turn through the edge as the signed-in user, tool server lab-mcp, model
# coder (the e2e Gemini mock calls the tool named in the message). Sets TURN (the saved chat's body).
TURN=""
turn() {
  local out id mid ok_=0 auth=(-H 'content-type: application/json' -H "Authorization: Bearer $TOKEN")
  out="$(bc j-202 "${auth[@]}" -d '{"chat":{"title":"'"$1"'","messages":[]}}' "https://$CODE/api/v1/chats/new")"
  id="$(hp 'J()["id"]' <<<"$out")"
  [[ "$id" =~ ^[0-9a-f-]{36}$ ]] || { TURN="no chat: $(brief "$out")"; return; }
  CHATS+=("$id")
  mid="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  bc j-202 -m 150 "${auth[@]}" -d '{"model":"coder","stream":true,"chat_id":"'"$id"'","id":"'"$mid"'","tool_ids":["server:mcp:lab-mcp"],"params":{"function_calling":"native"},"messages":[{"role":"user","content":"'"${2:-What are my absences? Use get_my_absences.}"'"}]}' \
    "https://$CODE/api/chat/completions" >/dev/null
  for _ in $(seq 1 30); do
    TURN="$(bc j-202 "${auth[@]}" "https://$CODE/api/v1/chats/$id")"
    [[ "$(hp 'J()["chat"]["history"]["messages"]["'"$mid"'"].get("done") is True' <<<"$TURN")" == True ]] && { ok_=1; break; }
    sleep 2
  done
  ((ok_)) || TURN+=$'\n(not done)'
}
abs() { hp '" ".join(sorted(set(re.findall(r"ABS-\d+", B)), key=lambda x: int(x[4:]))) or "none"' <<<"$1"; }
# mcp_spans <since epoch>: "<mcp.method.name> <gen_ai.tool.name> <enduser.pseudo.id>" of lab-gateway's
# MCP spans from Open WebUI's pod IP (Jaeger v3 API, OTLP JSON), one per line.
mcp_spans() {
  local ip from to
  ip="$(k -n $A get pods -l app=open-webui -o jsonpath='{.items[0].status.podIP}' 2>/dev/null)"
  from="$(date -u -d "@$(($1 - 60))" +%Y-%m-%dT%H:%M:%SZ)"; to="$(date -u -d '+1 min' +%Y-%m-%dT%H:%M:%SZ)"
  k get --raw "/api/v1/namespaces/observability/services/http:jaeger:16686/proxy/api/v3/traces?query.service_name=lab-gateway&query.start_time_min=$from&query.start_time_max=$to&query.search_depth=100" 2>/dev/null |
    python3 -c 'import json, sys
try: rs = json.load(sys.stdin)["result"]["resourceSpans"]
except Exception: rs = []
for r in rs:
    for ss in r.get("scopeSpans", []):
        for s in ss.get("spans", []):
            a = {x["key"]: list(x["value"].values())[0] for x in s.get("attributes", [])}
            if "mcp.method.name" in a and a.get("client.address") == sys.argv[1] and int(s["startTimeUnixNano"]) >= int(sys.argv[2]) * 10**9:
                print(a["mcp.method.name"], a.get("gen_ai.tool.name", "-"), a.get("enduser.pseudo.id", "-"))' "$ip" "$1"
}

# AC1: the tool turn returns only Marta's rows; the gateway's MCP span carries her sub.
AC1=0
if ((SIGNED_IN == 0)); then echo "SKIP #202 AC1 a chat tool turn get_my_absences as Marta (no signed-in user)"
else
  t0="$(date +%s)"
  turn "smoke-202-tool"
  got="$(abs "$TURN")"
  if [[ "$got" == "ABS-1 ABS-2 ABS-3" ]]; then AC1=1; ok "#202 AC1 a chat tool turn get_my_absences as Marta returns only her rows ($got)"
  else bad "#202 AC1 a chat tool turn get_my_absences as Marta returns ABS-1 ABS-2 ABS-3: got '$got' $(brief "$TURN")"; fi
  spans=""
  for _ in $(seq 1 15); do spans="$(mcp_spans "$t0")"; grep -q "^tools/call " <<<"$spans" && break; sleep 3; done
  who="$(awk '$1 == "tools/call" {print $2, $3; exit}' <<<"$spans")"
  if [[ -n "$MARTA_ID" && "$who" == *"get_my_absences $MARTA_ID" ]]; then ok "#202 AC1 lab-gateway's tools/call span from Open WebUI carries Marta's sub ($MARTA_ID)"
  else bad "#202 AC1 lab-gateway's tools/call span from Open WebUI carries Marta's sub '$MARTA_ID': got '$who'"; fi
fi

# #209 AC3: a model that keeps calling tools (the e2e mock, on "again and again") is stopped after 8
# rounds, OpenCode's contoso-assistant step limit (control: AC1's turn, one round, completed).
if ((AC1 == 0)); then echo "SKIP #209 AC3 tool rounds are capped at 8 (control: AC1 failed)"
else
  t2="$(date +%s)"
  turn "smoke-209-loop" "Call get_my_absences again and again."
  n=0
  for _ in $(seq 1 10); do n="$(mcp_spans "$t2" | grep -c '^tools/call ')"; ((n >= 8)) && break; sleep 3; done
  sleep 5; n="$(mcp_spans "$t2" | grep -c '^tools/call ')"
  if [[ "$n" == 8 && "$TURN" != *"(not done)" ]]; then ok "#209 AC3 a model that never stops calling tools is cut off after 8 rounds (8 tools/call); the answer completes"
  else bad "#209 AC3 tool rounds are capped at 8: $n tools/call spans$([[ "$TURN" == *"(not done)" ]] && echo ', the answer never completed')"; fi
fi

# AC2: with Marta's contoso session ended and her token due for refresh, the turn gets no tool and
# no /mcp request leaves Open WebUI (control: AC1, same turn with a live session).
if ((AC1 == 0)); then echo "SKIP #202 AC2 an ended contoso session sends no /mcp request (control: AC1 failed)"
else
  kca create "users/$MARTA_ID/logout" -b '{}' >/dev/null
  t1="$(date +%s)"
  turn "smoke-202-ended"
  got="$(abs "$TURN")"
  sleep 10 # the gateway's spans of a request reach Jaeger within seconds (AC1's did)
  n="$(mcp_spans "$t1" | grep -c .)"
  if [[ "$got" == none && "$n" == 0 ]]; then ok "#202 AC2 Marta's contoso session ended: the tool turn gets no rows and lab-gateway sees no /mcp request from Open WebUI"
  else bad "#202 AC2 Marta's contoso session ended: no rows and no /mcp request: rows '$got', $n MCP spans from Open WebUI"; fi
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
  # #209 AC2: lab-gateway prepended the catalog's assistant prompt (the mock echoes a system message).
  if e2e; then
    if grep -qF '(system: You are the Contoso Iberia assistant' <<<"$out"; then ok "#209 AC2 the model got the Contoso assistant prompt as its system message"
    else bad "#209 AC2 the model got the Contoso assistant prompt as its system message: '$reply'"; fi
  fi
else bad "#88 AC2 a chat on fast through Open WebUI: $(code "$out") '$reply' $(abrief "$out")"; fi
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
want_off=(enable_code_execution enable_code_interpreter enable_direct_connections enable_community_sharing enable_image_generation enable_signup enable_login_form enable_version_update_check enable_tools enable_functions enable_memories enable_automations enable_api_keys)
feat="$(sed '$d' <<<"$cfg" | python3 -c 'import json, sys
try: f = json.loads(sys.stdin.read())["features"]
except Exception: f = {}
print(" ".join("%s=%s" % (k, str(f.get(k)).lower()) for k in sys.argv[1:]))' "${want_off[@]}" auth_trusted_header enable_web_search)"
want="$(for f in "${want_off[@]}" auth_trusted_header; do printf '%s=false ' "$f"; done)enable_web_search=true"
if [[ "$feat" == "$want" ]]; then ok "#88 AC3 /api/config: code execution, interpreter, direct connections, sharing, images, signup, login form, update check, tools/functions, memories, automations, API keys, trusted header off; web search on"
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
  bad "#88 AC5 a chat survives a restart: creating it failed: $(code "$out") $(abrief "$out")"; CHAT_ID=""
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
  list="$(api GET /api/v1/chats/ "$TOKEN")"
  if [[ "$(code "$list")" == 200 ]] && py '[c["id"] for c in d]' <<<"$list" | grep -qF "\"$CHAT_ID\""; then
    ok "#88 AC5 chat '$title' is still listed after its pod is replaced"
  else bad "#88 AC5 chat '$title' is still listed after its pod is replaced: $(code "$list") $(abrief "$list")"; fi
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
if [[ "$got" == " lab-gateway-chat-key open-webui open-webui-oidc |static tmp " ]]; then ok "#88 AC6 open-webui references only Secrets open-webui, open-webui-oidc and lab-gateway-chat-key; emptyDirs only static and tmp"
else bad "#88 AC6 only Secrets open-webui, open-webui-oidc and lab-gateway-chat-key, emptyDirs static and tmp: got '$got'"; fi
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
mcp="$(ptcp open-webui lab-gateway.$P.svc 80) $(ptcp open-webui keycloak.identity.svc 8080)"
if [[ "$gw" == OPEN && "$sxc" == OPEN && "$mcp" == "OPEN OPEN" ]]; then ok "#88 AC7 Open WebUI reaches lab-gateway:8080 (chat), :80 (/mcp, #202), keycloak:8080 (#202) and searxng:8080"
else bad "#88 AC7 Open WebUI reaches lab-gateway:8080 ($gw), :80 and keycloak:8080 ($mcp), searxng:8080 ($sxc)"; fi
if [[ "$gw" != OPEN ]]; then echo "SKIP #88 AC7 Open WebUI can't reach the node, the API server or other namespaces (control failed)"
else
  open=""
  for t in "$node 6443" "$node 10250" "kubernetes.default.svc 443" "otel-collector.observability.svc 4317"; do
    [[ "$(ptcp open-webui "${t% *}" "${t#* }")" == OPEN ]] && open+=" $t"
  done
  # Every Service port in identity but Keycloak's own (#202: realm contoso).
  idsvc="$(k -n identity get services -o jsonpath='{range .items[*]}{.metadata.name}.identity.svc {.spec.ports[0].port}{"\n"}{end}' 2>/dev/null | grep -v '^keycloak\(-nodeport\)\?\.identity\.svc ')"
  while read -r h p; do [[ -n "$h" && "$(ptcp open-webui "$h" "$p")" == OPEN ]] && open+=" $h:$p"; done <<<"$idsvc"
  if [[ -z "$open" ]]; then ok "#88 AC7 Open WebUI can't reach the node (6443, 10250), the API server, the collector${idsvc:+ or identity ($(wc -l <<<"$idsvc") Services)}"
  else bad "#88 AC7 Open WebUI can't reach the node, API server, collector or identity: open$open"; fi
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
else bad "#88 AC8 a web search via SearXNG returns result URLs: $(code "$out") $(abrief "$out")"; fi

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
