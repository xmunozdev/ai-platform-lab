#!/usr/bin/env bash
# Keycloak + its Postgres in identity (ADR 0016): realm contoso issues the tokens the gateway
# trusts, the admin console answers on the tunnel only, only labelled clients reach Keycloak and
# only Keycloak reaches Postgres, and data survives restarts.
# API checks run from a curl probe labelled lab.ai/keycloak-client=true, the way public-gateway and
# oauth2-proxy call it. The probe gets the Secrets as env vars and uses them only inside the pod's
# shell: values never reach this script's output. The tunnel checks run from a hostNetwork pod
# ("on the VM", where the SSH tunnel lands). The restart test runs last. Probes carry smoke=keycloak.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
I=identity
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
ISSUER=https://auth.lab.xmunoz.dev/realms/lab-admin
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
PERSIST_CREATED=0
DIRECT_CREATED=0
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  if ((PERSIST_CREATED)); then delete_persist >/dev/null 2>&1; fi
  if ((DIRECT_CREATED)); then delete_direct >/dev/null 2>&1; fi
  k -n $I delete pod -l smoke=keycloak --ignore-not-found --timeout=60s >/dev/null 2>&1
  k -n $SMOKE_NODE_NS delete pod -l smoke=keycloak --ignore-not-found --timeout=60s >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# ---------------------------------------------------------------- probes
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
start_probe() { # name labels [image [command-json [pod-securityContext-json [env-json]]]]
  local img="${3:-$IMAGE}" cmd="${4:-[\"sleep\",\"900\"]}" psc="${5:-{\}}" env="${6:-[]}"
  k -n $I run "$1" --image="$img" --restart=Never --labels="smoke=keycloak,$2" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"securityContext":'"$psc"',"containers":[{"name":"c","image":"'"$img"'","command":'"$cmd"',"env":'"$env"','"$spec"'}]}}' >/dev/null 2>&1
}
sref() { echo '{"name":"'"$1"'","valueFrom":{"secretKeyRef":{"name":"'"$2"'","key":"'"$3"'"}}}'; }
kc_env="[{\"name\":\"KC\",\"value\":\"http://keycloak:8080\"},$(sref KCU keycloak-admin username),$(sref KCP keycloak-admin password),$(sref CS keycloak-clients opencode-web-client-secret),$(sref AN keycloak-contoso-users ana),$(sref LU keycloak-contoso-users luis),$(sref MA keycloak-contoso-users marta)]"
start_probe smoke-kc "lab.ai/keycloak-client=true" "$CURL_IMAGE" '["sleep","900"]' '{}' "$kc_env"
start_probe smoke-none "role=other"
probes=("$I/smoke-kc" "$I/smoke-none")
if e2e; then
  start_probe smoke-target "smoke-role=egress-target" "$IMAGE" '["httpd","-f","-p","443","-h","/tmp"]' \
    '{"sysctls":[{"name":"net.ipv4.ip_unprivileged_port_start","value":"0"}]}'
  start_probe smoke-egress-ctl "smoke-role=egress-control"
  probes+=("$I/smoke-target" "$I/smoke-egress-ctl")
fi
# A curl pod in the node's network namespace, i.e. "on the VM". hostNetwork needs
# lab-smoke (PSA privileged, hostNetwork-only VAP; the lab namespaces enforce baseline).
k -n $SMOKE_NODE_NS run smoke-kc-node --image="$CURL_IMAGE" --restart=Never --labels="smoke=keycloak" \
  --overrides='{"spec":{"hostNetwork":true,"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$CURL_IMAGE"'","command":["sleep","900"],'"$spec"'}]}}' >/dev/null 2>&1
probes+=("$SMOKE_NODE_NS/smoke-kc-node")
for p in "${probes[@]}"; do k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"

# ---------------------------------------------------------------- helpers
# kcurl <curl args>: from smoke-kc; prints the body, then the HTTP status on the last line.
kcurl() { k -n $I exec smoke-kc -- curl -sS -m 30 -w '\n%{http_code}' "$@" 2>&1; }
# adm <method> <path under /admin/realms> [json]: admin REST call as the bootstrap admin. The token
# is fetched and used inside the pod (master tokens live 60 s).
adm() {
  # shellcheck disable=SC2016 # expanded by the probe's shell
  k -n $I exec smoke-kc -- sh -c '
    t="$(curl -sS -m 30 -d grant_type=password -d client_id=admin-cli --data-urlencode "username=$KCU" \
      --data-urlencode "password=$KCP" "$KC/realms/master/protocol/openid-connect/token" |
      sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p")"
    if [ -n "$3" ]; then
      curl -sS -m 30 -X "$1" -w "\n%{http_code}" -H "Authorization: Bearer $t" \
        -H "content-type: application/json" -d "$3" "$KC/admin/realms$2"
    else curl -sS -m 30 -X "$1" -w "\n%{http_code}" -H "Authorization: Bearer $t" "$KC/admin/realms$2"; fi
  ' adm "$1" "$2" "${3:-}" 2>&1
}
code() { tail -1 <<<"$1"; }
# py <python expression over d>: evaluates against the JSON body of an answer (all but the last line).
py() {
  sed '$d' | python3 -c 'import json, sys
try: d = json.loads(sys.stdin.read())
except Exception: print("<not json>"); sys.exit()
try: r = eval(sys.argv[1])
except Exception as e: r = "<" + type(e).__name__ + ">"
print(json.dumps(r) if isinstance(r, (list, dict)) else r)' "$1"
}
brief() { sed '$d' <<<"$1" | tr '\n' ' ' | cut -c1-160; }
# tcp <probe> <host> <port>: OPEN or CLOSED (busybox nc).
tcp() { k -n $I exec "$1" -- sh -c "nc -z -w 5 $2 $3 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }
# ktcp <host> <port>: the same from inside the Keycloak pod (bash /dev/tcp).
ktcp() {
  # shellcheck disable=SC2016 # expanded by the pod's bash
  k -n $I exec deploy/keycloak -c keycloak -- bash -c 'timeout 5 bash -c "</dev/tcp/$1/$2" 2>/dev/null && echo OPEN || echo CLOSED' \
    ktcp "$1" "$2" 2>&1 | tail -1
}
delete_persist() {
  local id
  id="$(adm GET "/lab-admin/clients?clientId=smoke-persist" | py 'd[0]["id"] if d else ""')"
  [[ -n "$id" && "$id" != "<"* ]] && adm DELETE "/lab-admin/clients/$id" >/dev/null
}
delete_direct() {
  local id
  id="$(adm GET "/contoso/clients?clientId=smoke-direct" | py 'd[0]["id"] if d else ""')"
  [[ -n "$id" && "$id" != "<"* ]] && adm DELETE "/contoso/clients/$id" >/dev/null
}

# ---------------------------------------------------------------- issuer through the Service
out=""
for _ in 1 2 3 4 5 6; do
  out="$(kcurl http://keycloak:8080/realms/lab-admin/.well-known/openid-configuration)"
  [[ "$(code "$out")" == 200 ]] && break
  sleep 5
done
iss="$(py 'd["issuer"]' <<<"$out")"
if [[ "$(code "$out")" == 200 && "$iss" == "$ISSUER" ]]; then ok "the in-cluster Service returns issuer $iss"
else bad "the in-cluster Service returns issuer $ISSUER: $(code "$out") '$iss' $(brief "$out")"; fi

# ---------------------------------------------------------------- realm contoso
# A smoke-only copy of lab-cli with direct grants (the real flow needs a browser): same scope
# mappings and audience mapper, so its tokens carry what lab-cli's would. Passwords stay in the
# probe (Secret keycloak-contoso-users as env), which prints only the claims compared.
C_ISSUER=https://auth.lab.xmunoz.dev/realms/contoso
delete_direct >/dev/null 2>&1 # leftover of an interrupted run
lc="$(adm GET "/contoso/clients?clientId=lab-cli")"
direct="$(py 'json.dumps({**{k: v for k, v in d[0].items() if k not in ("id", "protocolMappers")}, "clientId": "smoke-direct", "directAccessGrantsEnabled": True, "standardFlowEnabled": False, "redirectUris": [], "protocolMappers": [{k: v for k, v in m.items() if k != "id"} for m in d[0].get("protocolMappers", [])]})' <<<"$lc")"
roles="$(py '[r for r in d]' <<<"$(adm GET "/contoso/clients/$(py 'd[0]["id"]' <<<"$lc")/scope-mappings/realm")")"
out="$(adm POST /contoso/clients "$direct")"
direct_ok=0
if [[ "$(code "$out")" == 201 ]]; then
  DIRECT_CREATED=1
  did="$(adm GET "/contoso/clients?clientId=smoke-direct" | py 'd[0]["id"]')"
  [[ "$(code "$(adm POST "/contoso/clients/$did/scope-mappings/realm" "$roles")")" == 204 ]] && direct_ok=1
fi
# login <user> <env var with the password> [suffix]: the password grant's status, then the token's
# claims as "iss aud-has-lab-gateway lifetime roles" (or the error).
login() {
  # shellcheck disable=SC2016 # expanded by the probe's shell
  out="$(k -n $I exec smoke-kc -- sh -c 'eval "p=\$$2"
    curl -sS -m 30 -w "\n%{http_code}" -d grant_type=password -d client_id=smoke-direct -d scope=openid \
      --data-urlencode "username=$1" --data-urlencode "password=$p$3" "$KC/realms/contoso/protocol/openid-connect/token" |
      sed "s/.*\"access_token\":\"[^.]*\.\([^.]*\)\..*/\1/"' login "$1" "$2" "${3:-}" 2>&1)"
  echo "$(code "$out") $(sed '$d' <<<"$out" | python3 -c 'import base64, json, sys
s = sys.stdin.read().strip()
try: d = json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))
except Exception:
    e = json.loads(s) if s.startswith("{") else {}
    print(e.get("error", "<not a token>"), e.get("error_description", "")); sys.exit()
aud = d.get("aud"); aud = aud if isinstance(aud, list) else [aud]
print(d.get("iss"), "lab-gateway" in aud, d.get("exp", 0) - d.get("iat", 0), ",".join(sorted(d.get("realm_access", {}).get("roles", []))))' 2>&1)"
}
if ((direct_ok == 0)); then bad "tokens of Marta, Ana, Luis: couldn't create client smoke-direct ($(code "$out") $(brief "$out"))"
else
  for u in marta:MA:employee ana:AN:employee,hr luis:LU:employee,finance; do
    IFS=: read -r user var want <<<"$u"
    got="$(login "$user" "$var")"
    if [[ "$got" == "200 $C_ISSUER True 300 $want" ]]; then ok "$user's token: issuer $C_ISSUER, aud lab-gateway, 5 min, realm roles $want only"
    else bad "$user's token: issuer $C_ISSUER, aud lab-gateway, 5 min, realm roles $want only: got '$got'"; fi
  done
fi
delete_direct >/dev/null 2>&1 && DIRECT_CREATED=0

# ---------------------------------------------------------------- admin console via the tunnel only
lo_ok=0
out="$(k -n $SMOKE_NODE_NS exec smoke-kc-node -- curl -sS -m 30 -w '\n%{http_code}' http://127.0.0.1:30081/admin/master/console/ 2>&1)"
if [[ "$(code "$out")" == 200 ]]; then ok "from the node, 127.0.0.1:30081 serves the admin console"; lo_ok=1
else bad "from the node, 127.0.0.1:30081 serves the admin console: $(code "$out") $(brief "$out")"; fi
# Every URL the console hands the browser is on the tunnel. keycloak-js loads its 3p-cookie
# iframe from authServerUrl; on any other host the console times out ("3rd party check iframe").
urls="$(grep -oE '"(authUrl|authServerUrl|serverBaseUrl|adminBaseUrl)": *"[^"]*"' <<<"$out" | tr -d ' ' | sort | xargs)"
want='authServerUrl:http://localhost:8081 authUrl:http://localhost:8081 adminBaseUrl:http://localhost:8081 serverBaseUrl:http://localhost:8081'
want="$(tr ' ' '\n' <<<"$want" | sort | xargs)"
if [[ "$urls" == "$want" ]]; then ok "the console's authUrl, authServerUrl, serverBaseUrl and adminBaseUrl are http://localhost:8081"
else bad "the console's auth/server/admin URLs are http://localhost:8081: got '$urls'"; fi
out="$(k -n $SMOKE_NODE_NS exec smoke-kc-node -- curl -sS -m 30 -w '\n%{http_code}' http://127.0.0.1:30081/realms/master/.well-known/openid-configuration 2>&1)"
got="$(py 'd["issuer"] + " " + d["authorization_endpoint"]' <<<"$out")"
if [[ "$got" == "http://localhost:8081/realms/master http://localhost:8081/realms/master/protocol/openid-connect/auth" ]]; then
  ok "master realm (admin login) is on the tunnel: issuer http://localhost:8081/realms/master"
else bad "master realm (admin login) is on the tunnel: $(code "$out") '$got'"; fi
node_ips="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}' 2>&1)"
if ((lo_ok == 0)); then echo "SKIP the node's InternalIPs refuse :30081 (control: 127.0.0.1:30081 failed)"
elif [[ -z "$node_ips" || ! "$node_ips" =~ ^[0-9a-fA-F.:\ ]+$ ]]; then bad "the node's InternalIPs refuse :30081: no InternalIP ('$node_ips')"
else
  for ip in $node_ips; do
    host="$ip"; [[ "$ip" == *:* ]] && host="[$ip]"
    if [[ "$ip" == 127.* || "$ip" == ::1 ]]; then bad "the node's InternalIP $ip:30081 is refused: InternalIP is loopback"; continue; fi
    out="$(k -n $SMOKE_NODE_NS exec smoke-kc-node -- sh -c "curl -gs -m 5 -o /dev/null http://$host:30081/admin/ 2>/dev/null; echo \" rc=\$?\"" 2>&1)"
    if [[ "$out" == *" rc=7" ]]; then ok "the node's InternalIP $host:30081 refuses the connection (127.0.0.1 answers)"
    else bad "the node's InternalIP $host:30081 refuses the connection: $(tr '\n' ' ' <<<"$out")"; fi
  done
fi

# ---------------------------------------------------------------- NetworkPolicies
# Controls: a labelled client reaches Keycloak; Keycloak reaches Postgres.
out="$(kcurl -o /dev/null http://keycloak:8080/realms/lab-admin)"
kc_ok=0; [[ "$(code "$out")" == 200 ]] && kc_ok=1
if ((kc_ok)); then ok "a pod labelled lab.ai/keycloak-client=true reaches Keycloak"
else bad "a pod labelled lab.ai/keycloak-client=true reaches Keycloak: $(code "$out")"; fi
pg_ok=0; [[ "$(ktcp keycloak-postgres 5432)" == OPEN ]] && pg_ok=1
if ((pg_ok)); then ok "Keycloak reaches its Postgres"
else bad "Keycloak reaches its Postgres"; fi
if e2e; then
  # Pods have no DNS name: reach the target by IP.
  tip="$(k -n $I get pod smoke-target -o jsonpath='{.status.podIP}' 2>&1)"
  tgt_ok=0; [[ "$(tcp smoke-egress-ctl "$tip" 443)" == OPEN ]] && tgt_ok=1
  # Unlabelled control whose own egress allows both: only their ingress can stop it.
  if ((tgt_ok == 0 || kc_ok == 0 || pg_ok == 0)); then
    echo "SKIP Keycloak and Postgres ingress reject an unlabelled pod (a control failed)"
  else
    if [[ "$(tcp smoke-egress-ctl keycloak 8080)" == CLOSED ]]; then ok "Keycloak rejects an unlabelled pod whose egress allows it"
    else bad "Keycloak rejects an unlabelled pod whose egress allows it: open"; fi
    if [[ "$(tcp smoke-egress-ctl keycloak-postgres 5432)" == CLOSED ]]; then ok "Postgres rejects a pod other than Keycloak whose egress allows it"
    else bad "Postgres rejects a pod other than Keycloak whose egress allows it: open"; fi
  fi
  # Keycloak's egress: Postgres only. Control: the target accepts the egress-control pod.
  if ((tgt_ok == 0)); then echo "SKIP Keycloak's egress is Postgres only (target unreachable)"
  else
    if [[ "$(ktcp "$tip" 443)" == CLOSED ]]; then ok "Keycloak's egress is Postgres only (an open in-cluster target is unreachable)"
    else bad "Keycloak's egress is Postgres only: reached smoke-target:443"; fi
  fi
fi
# Every environment: an unlabelled probe can't reach either (its default-deny egress or their ingress).
if ((kc_ok == 0 || pg_ok == 0)); then echo "SKIP an unlabelled probe can't reach Keycloak or Postgres (a control failed)"
elif [[ "$(tcp smoke-none keycloak 8080)" == CLOSED && "$(tcp smoke-none keycloak-postgres 5432)" == CLOSED ]]; then
  ok "an unlabelled probe can't reach Keycloak or Postgres"
else bad "an unlabelled probe can't reach Keycloak or Postgres: one is open"; fi

# ---------------------------------------------------------------- Flux applies it
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
JOB=keycloak-master-frontend-url
# The Job's logs (every attempt's pod) carry no token and not the admin password (compared inside the probe, which has
# it as KCP: the value never reaches this script).
# shellcheck disable=SC2016 # expanded by the probe's shell
got="$(k -n $I logs -l "job-name=$JOB" --tail=-1 --prefix 2>/dev/null | k -n $I exec -i smoke-kc -- sh -c '
  l="$(cat)"; [ -n "$l" ] || { echo empty; exit; }
  if printf "%s" "$l" | grep -qF -e "$KCP" -e access_token -e Bearer; then echo leak; else echo clean; fi' 2>&1)"
if [[ "$got" == clean ]]; then ok "Job $JOB's log has no token and no admin password"
else bad "Job $JOB's log has no token and no admin password: $got"; fi
flux_ready platform/keycloak || fail=1

# ---------------------------------------------------------------- restart test (last)
# A client created now must survive a Postgres and then a Keycloak pod restart. e2e only: on the
# VM a deploy's rollout already restarts both.
# wait_new <app> <old pod>: a new Ready pod replaced the old one.
wait_new() {
  for _ in $(seq 1 90); do
    p="$(k -n $I get pods -l app="$1" -o jsonpath='{.items[*].metadata.name}' 2>/dev/null)"
    [[ -n "$p" && "$p" != *"$2"* ]] && break
    sleep 2
  done
  k -n $I wait pod -l app="$1" --for=condition=Ready --timeout=420s >/dev/null 2>&1
}
if ! e2e; then echo "SKIP restart test (e2e only)"
else
delete_persist >/dev/null 2>&1 # leftover of an interrupted run
out="$(adm POST /lab-admin/clients '{"clientId":"smoke-persist","enabled":false,"publicClient":true,"standardFlowEnabled":false}')"
if [[ "$(code "$out")" != 201 ]]; then bad "the realm survives Postgres and Keycloak restarts: couldn't create test client ($(code "$out") $(brief "$out"))"
else
  PERSIST_CREATED=1
  for app in keycloak-postgres keycloak; do
    old="$(k -n $I get pods -l app=$app -o jsonpath='{.items[0].metadata.name}' 2>&1)"
    k -n $I delete pod "$old" --timeout=120s >/dev/null 2>&1
    wait_new $app "$old"
  done
  got=""
  for _ in $(seq 1 30); do
    got="$(adm GET "/lab-admin/clients?clientId=smoke-persist" | py 'len(d)')"
    [[ "$got" == 1 ]] && break
    sleep 5
  done
  realm="$(adm GET /lab-admin | py 'd.get("bruteForceProtected")')"
  if [[ "$got" == 1 && "$realm" == True ]]; then ok "realm lab-admin and a client created before survive a Postgres and a Keycloak restart"
  else bad "realm lab-admin and a client created before survive a Postgres and a Keycloak restart: client count '$got', realm '$realm'"; fi
  delete_persist >/dev/null 2>&1 && PERSIST_CREATED=0
fi
fi

exit $fail
