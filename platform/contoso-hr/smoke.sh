#!/usr/bin/env bash
# contoso-hr (ADR 0025): AC1 Marta sees only her absences, AC2 Luis only his reports and Ana every
# team, with tokens from Keycloak's real exchange (lab-gateway-exchange -> aud contoso-hr); AC3 a
# gateway-audience token gets 401 (control: AC1); AC4 a probe with the proxy's label outside
# platform can't connect (control: the same label in platform, AC1). Expired and foreign-signed
# tokens: app/test_server.py (runs at image build).
# Tokens are minted in a probe in identity (Secrets as env, never printed) through a temporary
# copy of lab-cli with direct grants (the real flow needs a browser), as platform/keycloak's smoke.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
I=identity P=platform A=agents
CURL_IMAGE=curlimages/curl:8.22.0
URL=http://contoso-hr.tools.svc.cluster.local:8080/mcp
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
DIRECT_CREATED=0

# ---------------------------------------------------------------- helpers
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
probe() { # namespace name labels [env-json]
  k -n "$1" run "$2" --image="$CURL_IMAGE" --restart=Never --labels="smoke=contoso-hr,$3" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"automountServiceAccountToken":false,"containers":[{"name":"c","image":"'"$CURL_IMAGE"'","command":["sleep","900"],"env":'"${4:-[]}"','"$spec"'}]}}' >/dev/null 2>&1
}
sref() { echo '{"name":"'"$1"'","valueFrom":{"secretKeyRef":{"name":"'"$2"'","key":"'"$3"'"}}}'; }
# adm <method> <path under /admin/realms> [json]: admin REST call; the token stays in the probe.
adm() {
  # shellcheck disable=SC2016 # expanded by the probe's shell
  k -n $I exec smoke-hr-kc -- sh -c '
    t="$(curl -sS -m 30 -d grant_type=password -d client_id=admin-cli --data-urlencode "username=$KCU" \
      --data-urlencode "password=$KCP" "$KC/realms/master/protocol/openid-connect/token" |
      sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p")"
    if [ -n "$3" ]; then set -- "$1" "$2" -d "$3"; else set -- "$1" "$2" -G; fi
    curl -sS -m 30 -X "$1" -w "\n%{http_code}" -H "Authorization: Bearer $t" -H "content-type: application/json" \
      "$3" ${4:+"$4"} "$KC/admin/realms$2"' adm "$1" "$2" "${3:-}" 2>&1
}
code() { tail -1 <<<"$1"; }
# py <python expression over d>: evaluates against the JSON body of an answer (all but the last line).
py() {
  sed '$d' | python3 -c 'import json, sys
try: d = json.loads(sys.stdin.read()); r = eval(sys.argv[1])
except Exception as e: r = "<" + type(e).__name__ + ">"
print(json.dumps(r) if isinstance(r, (list, dict)) else r)' "$1"
}
delete_direct() {
  local id
  id="$(adm GET "/contoso/clients?clientId=smoke-hr-direct" | py 'd[0]["id"] if d else ""')"
  [[ -n "$id" && "$id" != "<"* ]] && adm DELETE "/contoso/clients/$id" >/dev/null
}
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  if ((DIRECT_CREATED)); then delete_direct >/dev/null 2>&1; fi
  for ns in $I $P $A; do k -n "$ns" delete pod -l smoke=contoso-hr --ignore-not-found --timeout=60s >/dev/null 2>&1; done
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# ---------------------------------------------------------------- probes
kc_env="[{\"name\":\"KC\",\"value\":\"http://keycloak:8080\"},$(sref KCU keycloak-admin username),$(sref KCP keycloak-admin password),$(sref AN keycloak-contoso-users ana),$(sref LU keycloak-contoso-users luis),$(sref MA keycloak-contoso-users marta),$(sref GX keycloak-gateway-exchange client-secret)]"
probe $I smoke-hr-kc "lab.ai/keycloak-client=true" "$kc_env"
# Only the proxy's policy label, in platform: the control for AC4.
probe $P smoke-hr-gw "gateway.networking.k8s.io/gateway-name=lab-gateway"
probes=("$I/smoke-hr-kc" "$P/smoke-hr-gw")
if e2e; then
  probe $A smoke-hr-out "gateway.networking.k8s.io/gateway-name=lab-gateway,smoke-role=contoso-hr-egress-control"
  probes+=("$A/smoke-hr-out")
fi
for p in "${probes[@]}"; do k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"
delete_direct >/dev/null 2>&1 # leftover of an interrupted run

# ---------------------------------------------------------------- tokens
# tokens <user> <env var with the password>: "<gateway token> <exchanged token>" (empty on failure).
tokens() {
  # shellcheck disable=SC2016 # expanded by the probe's shell
  k -n $I exec smoke-hr-kc -- sh -c 'eval "p=\$$2"
    at() { sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p"; }
    t="$(curl -sS -m 30 -d grant_type=password -d client_id=smoke-hr-direct -d scope=openid \
      --data-urlencode "username=$1" --data-urlencode "password=$p" "$KC/realms/contoso/protocol/openid-connect/token" | at)"
    x="$(curl -sS -m 30 -u "lab-gateway-exchange:$GX" -d grant_type=urn:ietf:params:oauth:grant-type:token-exchange \
      -d subject_token_type=urn:ietf:params:oauth:token-type:access_token --data-urlencode "subject_token=$t" \
      -d audience=contoso-hr "$KC/realms/contoso/protocol/openid-connect/token" | at)"
    echo "$t $x"' tokens "$1" "$2" 2>/dev/null
}
lc="$(adm GET "/contoso/clients?clientId=lab-cli")"
direct="$(py 'json.dumps({**{k: v for k, v in d[0].items() if k not in ("id", "protocolMappers")}, "clientId": "smoke-hr-direct", "directAccessGrantsEnabled": True, "standardFlowEnabled": False, "redirectUris": [], "protocolMappers": [{k: v for k, v in m.items() if k != "id"} for m in d[0].get("protocolMappers", [])]})' <<<"$lc")"
roles="$(adm GET "/contoso/clients/$(py 'd[0]["id"]' <<<"$lc")/scope-mappings/realm" | py 'd')"
out="$(adm POST /contoso/clients "$direct")"
declare -A GW=() HR=()
if [[ "$(code "$out")" == 201 ]]; then
  DIRECT_CREATED=1
  did="$(adm GET "/contoso/clients?clientId=smoke-hr-direct" | py 'd[0]["id"]')"
  adm POST "/contoso/clients/$did/scope-mappings/realm" "$roles" >/dev/null
  for u in marta:MA luis:LU ana:AN; do
    read -r gw hr <<<"$(tokens "${u%:*}" "${u#*:}")"
    GW[${u%:*}]="$gw" HR[${u%:*}]="$hr"
  done
else echo "FAIL couldn't create client smoke-hr-direct: $(code "$out") $(sed '$d' <<<"$out" | cut -c1-200)"; fail=1; fi
delete_direct >/dev/null 2>&1 && DIRECT_CREATED=0

# ---------------------------------------------------------------- MCP calls
# call <probe ns/name> <token> <tool>: "<http status> <employees in the rows, sorted>" or the error.
call() {
  local body='{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"'"$3"'","arguments":{}}}' out
  out="$(k -n "${1%/*}" exec "${1#*/}" -- curl -sS -m 10 -w '\n%{http_code}' -X POST "$URL" \
    -H "Authorization: Bearer $2" -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
    -d "$body" 2>&1)"
  echo "$(code "$out") $(py '",".join(sorted({r["employee"] for r in d["result"]["structuredContent"]["result"]})) if "result" in d else d.get("error")' <<<"$out")"
}
c1="$(call $P/smoke-hr-gw "${HR[marta]:-none}" get_my_absences)"
if [[ "$c1" == "200 marta" ]]; then ok "AC1 Marta's contoso-hr token: get_my_absences returns only her rows"
else bad "AC1 Marta's contoso-hr token: get_my_absences returns only her rows: got '$c1'"; fi
got="$(call $P/smoke-hr-gw "${HR[luis]:-none}" get_team_absences) | $(call $P/smoke-hr-gw "${HR[ana]:-none}" get_team_absences)"
if [[ "$got" == "200 jordi,marta | 200 ana,carmen,elena,jordi,luis,marta,pablo" ]]; then
  ok "AC2 get_team_absences: Luis gets his reports only, Ana (hr) every team"
else bad "AC2 get_team_absences: Luis gets his reports only, Ana (hr) every team: got '$got'"; fi
got="$(call $P/smoke-hr-gw "${GW[marta]:-none}" get_my_absences)"
if [[ "$c1" != "200 marta" ]]; then echo "SKIP AC3 Marta's gateway token (aud lab-gateway) gets 401 (control: AC1 failed)"
elif [[ "$got" == "401 invalid_token" ]]; then ok "AC3 Marta's gateway token (aud lab-gateway, not exchanged) gets 401 (control: AC1 200)"
else bad "AC3 Marta's gateway token (aud lab-gateway, not exchanged) gets 401: got '$got'"; fi
if ! e2e; then echo "SKIP AC4 a probe with the proxy's label outside platform can't connect (e2e only: its egress policy)"
else
  got="$(k -n $A exec smoke-hr-out -- curl -sS -m 5 -o /dev/null -w '%{http_code}' "$URL" 2>/dev/null)"
  if [[ "$c1" != "200 marta" ]]; then echo "SKIP AC4 a probe with the proxy's label in agents can't connect (control: AC1 failed)"
  elif [[ "$got" == 000 ]]; then ok "AC4 a probe with the proxy's label in agents can't connect (control: the same label in platform, AC1)"
  else bad "AC4 a probe with the proxy's label in agents can't connect: got '$got'"; fi
fi
exit "$fail"
