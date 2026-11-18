#!/usr/bin/env bash
# #79 AC1-AC6: Keycloak + its Postgres in identity, realm lab-admin (ADR 0016).
# #20: realm contoso (fake users, client lab-cli). #26: role manager, token exchange to contoso-hr.
# #140 AC1-AC4: Flux applies it; Job keycloak-master-frontend-url (no exec) pins master to the
# tunnel; the preflights are smoke checks; a second reconcile restarts nothing.
# API checks run from a curl probe labelled lab.ai/keycloak-client=true, the way #80's proxy and
# #82's oauth2-proxy will call it. The probe gets the Secrets as env vars and uses them only inside
# the pod's shell: values never reach this script's output. AC5 runs from a hostNetwork pod ("on the
# VM", where the SSH tunnel lands). The AC1 restart test runs last. Probes carry smoke=keycloak.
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
KC_IMAGE=quay.io/keycloak/keycloak:26.8.2@sha256:723b1d6e254c0fc96d5cffec860c7e0744d6a3277822b865bb538cf891575e41
PG_IMAGE=postgres:18.6-alpine3.24@sha256:9ba53c7d41ea093baf5c1ba635ba5434c4f979880527d49bb7d9237d3193085b
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
ISSUER=https://auth.lab.xmunoz.dev/realms/lab-admin
REDIRECT=https://code.lab.xmunoz.dev/oauth2/callback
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
kc_env="[{\"name\":\"KC\",\"value\":\"http://keycloak:8080\"},$(sref KCU keycloak-admin username),$(sref KCP keycloak-admin password),$(sref CS keycloak-clients opencode-web-client-secret),$(sref AN keycloak-contoso-users ana),$(sref LU keycloak-contoso-users luis),$(sref MA keycloak-contoso-users marta),$(sref GX keycloak-gateway-exchange client-secret)]"
start_probe smoke-kc "lab.ai/keycloak-client=true" "$CURL_IMAGE" '["sleep","900"]' '{}' "$kc_env"
start_probe smoke-none "role=other"
probes=("$I/smoke-kc" "$I/smoke-none")
if e2e; then
  start_probe smoke-target "smoke-role=egress-target" "$IMAGE" '["httpd","-f","-p","443","-h","/tmp"]' \
    '{"sysctls":[{"name":"net.ipv4.ip_unprivileged_port_start","value":"0"}]}'
  start_probe smoke-egress-ctl "smoke-role=egress-control"
  probes+=("$I/smoke-target" "$I/smoke-egress-ctl")
fi
# A curl pod in the node's network namespace, i.e. "on the VM" (as #51). hostNetwork needs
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

# ---------------------------------------------------------------- AC1 production mode, pins, limits
for d in keycloak:"$KC_IMAGE" keycloak-postgres:"$PG_IMAGE"; do
  name="${d%%:*}" want="${d#*:}"
  got="$(k -n $I get pods -l app="$name" -o jsonpath='{range .items[*]}{.spec.containers[0].image} {.status.phase}{"\n"}{end}' 2>&1)"
  if [[ "$got" == "$want Running" ]]; then ok "#79 AC1 one $name pod runs the pinned image"
  else bad "#79 AC1 one $name pod runs the pinned image $want: got '$got'"; fi
done
args="$(k -n $I get deploy keycloak -o jsonpath='{.spec.template.spec.containers[0].args}' 2>&1)"
if [[ "$args" == '["start","--import-realm"]' ]]; then ok "#79 AC1 Keycloak runs in production mode ($args)"
else bad "#79 AC1 Keycloak runs in production mode (start, not start-dev): args $args"; fi
for d in keycloak keycloak-postgres; do
  lim="$(k -n $I get deploy "$d" -o json | python3 -c 'import json, sys
s = json.load(sys.stdin)["spec"]["template"]["spec"]
cs = s.get("initContainers", []) + s["containers"]
miss = [c["name"] for c in cs for w in ("requests", "limits") for r in ("cpu", "memory") if r not in c.get("resources", {}).get(w, {})]
print(" ".join(sorted(set(miss))) or "all")' 2>&1)"
  if [[ "$lim" == all ]]; then ok "#79 AC1 every container of $d has CPU and memory requests and limits"
  else bad "#79 AC1 every container of $d has CPU and memory requests and limits: missing in $lim"; fi
done
pvc="$(k -n $I get pvc keycloak-postgres -o jsonpath='{.status.phase}' 2>&1)"
mnt="$(k -n $I get deploy keycloak-postgres -o jsonpath='{.spec.template.spec.volumes[?(@.name=="data")].persistentVolumeClaim.claimName}' 2>&1)"
if [[ "$pvc" == Bound && "$mnt" == keycloak-postgres ]]; then ok "#79 AC1 Postgres keeps its data on PVC keycloak-postgres (Bound)"
else bad "#79 AC1 Postgres keeps its data on PVC keycloak-postgres: phase '$pvc', mounted '$mnt'"; fi

# ---------------------------------------------------------------- AC2 issuer through the Service
out=""
for _ in 1 2 3 4 5 6; do
  out="$(kcurl http://keycloak:8080/realms/lab-admin/.well-known/openid-configuration)"
  [[ "$(code "$out")" == 200 ]] && break
  sleep 5
done
iss="$(py 'd["issuer"]' <<<"$out")"
if [[ "$(code "$out")" == 200 && "$iss" == "$ISSUER" ]]; then ok "#79 AC2 the in-cluster Service returns issuer $iss"
else bad "#79 AC2 the in-cluster Service returns issuer $ISSUER: $(code "$out") '$iss' $(brief "$out")"; fi

# ---------------------------------------------------------------- AC3 realm from Git, no users, no secrets
realm="$(adm GET /lab-admin)"
got="$(py '" ".join(str(d.get(x)) for x in ("registrationAllowed", "bruteForceProtected", "otpPolicyType"))' <<<"$realm")"
if [[ "$(code "$realm")" == 200 && "$got" == "False True totp" ]]; then
  ok "#79 AC3 realm lab-admin: registrationAllowed=false, bruteForceProtected=true, OTP policy totp"
else bad "#79 AC3 realm lab-admin: registrationAllowed=false, bruteForceProtected=true, OTP policy totp: $(code "$realm") '$got'"; fi
ra="$(adm GET /lab-admin/authentication/required-actions/CONFIGURE_TOTP)"
got="$(py '" ".join(str(d.get(x)) for x in ("enabled", "defaultAction"))' <<<"$ra")"
if [[ "$(code "$ra")" == 200 && "$got" == "True True" ]]; then ok "#79 AC3 CONFIGURE_TOTP is an enabled default required action"
else bad "#79 AC3 CONFIGURE_TOTP is an enabled default required action: $(code "$ra") '$got'"; fi
# The file in Git: no users or credentials, and every "secret" is an env placeholder.
cm="$(k -n $I get deploy keycloak -o jsonpath='{.spec.template.spec.volumes[?(@.name=="realms")].configMap.name}' 2>&1)"
got="$(k -n $I get configmap "$cm" -o jsonpath='{.data.lab-admin\.json}' 2>&1 | python3 -c 'import json, re, sys
d = json.load(sys.stdin)
bad = []
def walk(o, path):
    if isinstance(o, dict):
        for key, v in o.items():
            if key in ("users", "credentials", "federatedUsers") and v: bad.append(path + key)
            if key == "secret" and not re.fullmatch(r"\$\{[A-Z0-9_]+\}", str(v)): bad.append(path + key)
            walk(v, path + key + ".")
    elif isinstance(o, list):
        for i, v in enumerate(o): walk(v, path + str(i) + ".")
walk(d, "")
print(" ".join(bad) or "clean")' 2>&1)"
if [[ "$got" == clean ]]; then ok "#79 AC3 realm file ($cm) has no users or credentials; secrets are \${...} placeholders"
else bad "#79 AC3 realm file ($cm) has no users or credentials; secrets are placeholders: $got"; fi
# In e2e the realm is fresh; on the VM the owner's own user exists (Verify issue).
if e2e; then
  n="$(adm GET /lab-admin/users/count)"
  if [[ "$(code "$n")" == 200 && "$(sed '$d' <<<"$n")" == 0 ]]; then ok "#79 AC3 the imported realm has no users"
  else bad "#79 AC3 the imported realm has no users: $(code "$n") $(brief "$n")"; fi
fi

# ---------------------------------------------------------------- AC4 client opencode-web
cl="$(adm GET "/lab-admin/clients?clientId=opencode-web")"
got="$(py 'f"{len(d)} " + " ".join(str(d[0].get(x)) for x in ("publicClient", "standardFlowEnabled", "implicitFlowEnabled", "directAccessGrantsEnabled", "serviceAccountsEnabled", "clientAuthenticatorType")) + " " + ",".join(d[0].get("redirectUris", []))' <<<"$cl")"
if [[ "$(code "$cl")" == 200 && "$got" == "1 False True False False False client-secret $REDIRECT" ]]; then
  ok "#79 AC4 opencode-web: confidential, standard flow only, redirect URI exactly $REDIRECT"
else bad "#79 AC4 opencode-web: confidential, standard flow only, redirect URI exactly $REDIRECT: $(code "$cl") '$got'"; fi
# tok wrong|right: an authorization_code request with a fake code.
tok() {
  # shellcheck disable=SC2016 # expanded by the probe's shell
  k -n $I exec smoke-kc -- sh -c 'if [ "$1" = right ]; then s="$CS"; else s=not-the-client-secret; fi
    curl -sS -m 30 -w "\n%{http_code}" -d grant_type=authorization_code -d code=fake-auth-code \
      -d client_id=opencode-web --data-urlencode "client_secret=$s" --data-urlencode "redirect_uri=$2" \
      "$KC/realms/lab-admin/protocol/openid-connect/token"' tok "$1" "$REDIRECT" 2>&1
}
# Keycloak answers a wrong secret for an existing client with unauthorized_client (invalid_client
# only for an unknown client); the owner accepted that for AC4 (#79 comment).
out="$(tok wrong)"; err="$(py 'd.get("error")' <<<"$out")"
if [[ "$(code "$out")" == 401 && "$err" == unauthorized_client ]]; then
  ok "#79 AC4 a wrong client secret fails client auth (401 unauthorized_client)"
else bad "#79 AC4 a wrong client secret fails client auth (401 unauthorized_client): $(code "$out") '$err'"; fi
out="$(tok right)"; err="$(py 'd.get("error")' <<<"$out")"
if [[ "$(code "$out")" == 400 && "$err" == invalid_grant ]]; then ok "#79 AC4 the secret from keycloak-clients passes client auth (fake code: invalid_grant)"
else bad "#79 AC4 the secret from keycloak-clients passes client auth (fake code: invalid_grant): $(code "$out") '$err'"; fi

# ---------------------------------------------------------------- #20 realm contoso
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
if ((direct_ok == 0)); then bad "#20 AC1/AC2 tokens of Marta, Ana, Luis: couldn't create client smoke-direct ($(code "$out") $(brief "$out"))"
else
  for u in marta:MA:employee ana:AN:employee,hr luis:LU:employee,finance,manager; do
    IFS=: read -r user var want <<<"$u"
    got="$(login "$user" "$var")"
    if [[ "$got" == "200 $C_ISSUER True 300 $want" ]]; then ok "#20 AC1/AC2 $user's token: issuer $C_ISSUER, aud lab-gateway, 5 min, realm roles $want only"
    else bad "#20 AC1/AC2 $user's token: issuer $C_ISSUER, aud lab-gateway, 5 min, realm roles $want only: got '$got'"; fi
  done
  # A wrong password is refused. Control right after: the right one still works (one failure is
  # below the lockout threshold). Keycloak 26.8 answers 400 invalid_grant (RFC 6749 5.2), not 401.
  wrong="$(login marta MA -wrong)"; right="$(login marta MA)"
  if [[ "$right" != 200* ]]; then echo "SKIP #20 AC2 a wrong password for Marta is refused (control: right password got '$right')"
  elif [[ "$wrong" == "400 invalid_grant Invalid user credentials" ]]; then ok "#20 AC2 a wrong password for Marta is refused (400 invalid_grant; control: right password 200)"
  else bad "#20 AC2 a wrong password for Marta is refused: got '$wrong'"; fi
  # #26 token exchange (RFC 8693) of Marta's token, as client <1> for audience <2>: "200 <aud>
  # <sub is Marta's> <lifetime ≤ 300>" or "<code> <error> <description>". lab-gateway-exchange authenticates with
  # Secret keycloak-gateway-exchange (env GX in the probe); lab-cli is public (client_id only).
  exch() {
    # shellcheck disable=SC2016 # expanded by the probe's shell
    out="$(k -n $I exec smoke-kc -- sh -c 't="$(curl -sS -m 30 -d grant_type=password -d client_id=smoke-direct -d scope=openid \
        --data-urlencode username=marta --data-urlencode "password=$MA" "$KC/realms/contoso/protocol/openid-connect/token" |
        sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p")"
      echo "$t" | cut -d. -f2
      if [ "$1" = lab-gateway-exchange ]; then set -- "$1" "$2" -u "$1:$GX"; else set -- "$1" "$2" -d "client_id=$1"; fi
      curl -sS -m 30 -w "\n%{http_code}" "$3" "$4" -d grant_type=urn:ietf:params:oauth:grant-type:token-exchange \
        -d subject_token_type=urn:ietf:params:oauth:token-type:access_token --data-urlencode "subject_token=$t" \
        -d "audience=$2" "$KC/realms/contoso/protocol/openid-connect/token" |
        sed "s/.*\"access_token\":\"[^.]*\.\([^.]*\)\..*/\1/"' exch "$1" "$2" 2>&1)"
    echo "$(code "$out") $(sed '$d' <<<"$out" | python3 -c 'import base64, json, sys
subj, s = (sys.stdin.read().strip().split("\n", 1) + [""])[:2]
dec = lambda x: json.loads(base64.urlsafe_b64decode(x + "=" * (-len(x) % 4)))
try: msub = dec(subj).get("sub")
except Exception: print("<no token for Marta>"); sys.exit()
try: d = dec(s.strip())
except Exception:
    e = json.loads(s) if s.startswith("{") else {}
    print(e.get("error", "<not a token>"), e.get("error_description", "")); sys.exit()
life = d.get("exp", 0) - d.get("iat", 0)
print(d.get("aud"), d.get("sub") == msub, 0 < life <= 300)' 2>&1)"
  }
  ex_ok=0
  got="$(exch lab-gateway-exchange contoso-hr)"
  if [[ "$got" == "200 contoso-hr True True" ]]; then ok "#26 AC2 lab-gateway-exchange swaps Marta's token for one with aud contoso-hr, her sub, ≤ 5 min"; ex_ok=1
  else bad "#26 AC2 lab-gateway-exchange swaps Marta's token for aud contoso-hr, her sub, ≤ 5 min: got '$got'"; fi
  # Keycloak 26.8's reasons: a public client may not exchange; only contoso-hr is an audience.
  for c in "lab-cli:contoso-hr:Standard token exchange is not enabled" "lab-gateway-exchange:account:Requested audience not available"; do
    IFS=: read -r cl aud why <<<"$c"
    got="$(exch "$cl" "$aud")" what="#26 AC3 exchange as $cl for $aud is refused"
    if ((ex_ok == 0)); then echo "SKIP $what (control: AC2 exchange failed)"
    elif [[ "$got" == "400 invalid_request $why"* ]]; then ok "$what ($got; control: AC2 200)"
    else bad "$what: got '$got'"; fi
  done
fi
delete_direct >/dev/null 2>&1 && DIRECT_CREATED=0

# ---------------------------------------------------------------- AC5 admin console via the tunnel only
NP=keycloak-nodeport
got="$(k -n $I get service $NP -o jsonpath='{.spec.type} {.spec.ports[*].nodePort} {.spec.ports[*].targetPort} {.spec.selector}' 2>&1)"
if [[ "$got" == 'NodePort 30081 8080 {"app":"keycloak"}' ]]; then ok "#79 AC5 Service $NP is NodePort 30081 -> Keycloak 8080"
else bad "#79 AC5 Service $NP is NodePort 30081 -> Keycloak 8080: got '$got'"; fi
got="$(k -n $I get deploy keycloak -o json | python3 -c 'import json, sys
c = json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0]
e = {x["name"]: x for x in c.get("env", [])}
ref = lambda n: "{name}/{key}".format(**e.get(n, {}).get("valueFrom", {}).get("secretKeyRef", {"name": "-", "key": "-"}))
print(e.get("KC_HOSTNAME_ADMIN", {}).get("value"), ref("KC_BOOTSTRAP_ADMIN_USERNAME"), ref("KC_BOOTSTRAP_ADMIN_PASSWORD"))' 2>&1)"
if [[ "$got" == "http://localhost:8081 keycloak-admin/username keycloak-admin/password" ]]; then
  ok "#79 AC5 admin hostname http://localhost:8081; bootstrap admin from Secret keycloak-admin"
else bad "#79 AC5 admin hostname http://localhost:8081; bootstrap admin from Secret keycloak-admin: got '$got'"; fi
lo_ok=0
out="$(k -n $SMOKE_NODE_NS exec smoke-kc-node -- curl -sS -m 30 -w '\n%{http_code}' http://127.0.0.1:30081/admin/master/console/ 2>&1)"
if [[ "$(code "$out")" == 200 ]]; then ok "#79 AC5 from the node, 127.0.0.1:30081 serves the admin console"; lo_ok=1
else bad "#79 AC5 from the node, 127.0.0.1:30081 serves the admin console: $(code "$out") $(brief "$out")"; fi
# #96: every URL the console hands the browser is on the tunnel. keycloak-js loads its 3p-cookie
# iframe from authServerUrl; on any other host the console times out ("3rd party check iframe").
urls="$(grep -oE '"(authUrl|authServerUrl|serverBaseUrl|adminBaseUrl)": *"[^"]*"' <<<"$out" | tr -d ' ' | sort | xargs)"
want='authServerUrl:http://localhost:8081 authUrl:http://localhost:8081 adminBaseUrl:http://localhost:8081 serverBaseUrl:http://localhost:8081'
want="$(tr ' ' '\n' <<<"$want" | sort | xargs)"
if [[ "$urls" == "$want" ]]; then ok "#96 AC2 the console's authUrl, authServerUrl, serverBaseUrl and adminBaseUrl are http://localhost:8081"
else bad "#96 AC2 the console's auth/server/admin URLs are http://localhost:8081: got '$urls'"; fi
out="$(k -n $SMOKE_NODE_NS exec smoke-kc-node -- curl -sS -m 30 -w '\n%{http_code}' http://127.0.0.1:30081/realms/master/.well-known/openid-configuration 2>&1)"
got="$(py 'd["issuer"] + " " + d["authorization_endpoint"]' <<<"$out")"
if [[ "$got" == "http://localhost:8081/realms/master http://localhost:8081/realms/master/protocol/openid-connect/auth" ]]; then
  ok "#96 AC2 master realm (admin login) is on the tunnel: issuer http://localhost:8081/realms/master"
else bad "#96 AC2 master realm (admin login) is on the tunnel: $(code "$out") '$got'"; fi
node_ips="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}' 2>&1)"
if ((lo_ok == 0)); then echo "SKIP #79 AC5 the node's InternalIPs refuse :30081 (control: 127.0.0.1:30081 failed)"
elif [[ -z "$node_ips" || ! "$node_ips" =~ ^[0-9a-fA-F.:\ ]+$ ]]; then bad "#79 AC5 the node's InternalIPs refuse :30081: no InternalIP ('$node_ips')"
else
  for ip in $node_ips; do
    host="$ip"; [[ "$ip" == *:* ]] && host="[$ip]"
    if [[ "$ip" == 127.* || "$ip" == ::1 ]]; then bad "#79 AC5 the node's InternalIP $ip:30081 is refused: InternalIP is loopback"; continue; fi
    out="$(k -n $SMOKE_NODE_NS exec smoke-kc-node -- sh -c "curl -gs -m 5 -o /dev/null http://$host:30081/admin/ 2>/dev/null; echo \" rc=\$?\"" 2>&1)"
    if [[ "$out" == *" rc=7" ]]; then ok "#79 AC5 the node's InternalIP $host:30081 refuses the connection (127.0.0.1 answers)"
    else bad "#79 AC5 the node's InternalIP $host:30081 refuses the connection: $(tr '\n' ' ' <<<"$out")"; fi
  done
fi

# ---------------------------------------------------------------- AC6 NetworkPolicies
# Controls: a labelled client reaches Keycloak; Keycloak reaches Postgres.
out="$(kcurl -o /dev/null http://keycloak:8080/realms/lab-admin)"
kc_ok=0; [[ "$(code "$out")" == 200 ]] && kc_ok=1
if ((kc_ok)); then ok "#79 AC6 a pod labelled lab.ai/keycloak-client=true reaches Keycloak"
else bad "#79 AC6 a pod labelled lab.ai/keycloak-client=true reaches Keycloak: $(code "$out")"; fi
pg_ok=0; [[ "$(ktcp keycloak-postgres 5432)" == OPEN ]] && pg_ok=1
if ((pg_ok)); then ok "#79 AC6 Keycloak reaches its Postgres"
else bad "#79 AC6 Keycloak reaches its Postgres"; fi
if e2e; then
  # Pods have no DNS name: reach the target by IP.
  tip="$(k -n $I get pod smoke-target -o jsonpath='{.status.podIP}' 2>&1)"
  tgt_ok=0; [[ "$(tcp smoke-egress-ctl "$tip" 443)" == OPEN ]] && tgt_ok=1
  # Unlabelled control whose own egress allows both: only their ingress can stop it.
  if ((tgt_ok == 0 || kc_ok == 0 || pg_ok == 0)); then
    echo "SKIP #79 AC6 Keycloak and Postgres ingress reject an unlabelled pod (a control failed)"
  else
    if [[ "$(tcp smoke-egress-ctl keycloak 8080)" == CLOSED ]]; then ok "#79 AC6 Keycloak rejects an unlabelled pod whose egress allows it"
    else bad "#79 AC6 Keycloak rejects an unlabelled pod whose egress allows it: open"; fi
    if [[ "$(tcp smoke-egress-ctl keycloak-postgres 5432)" == CLOSED ]]; then ok "#79 AC6 Postgres rejects a pod other than Keycloak whose egress allows it"
    else bad "#79 AC6 Postgres rejects a pod other than Keycloak whose egress allows it: open"; fi
  fi
  # Keycloak's egress: Postgres only. Control: the target accepts the egress-control pod.
  if ((tgt_ok == 0)); then echo "SKIP #79 AC6 Keycloak's egress is Postgres only (target unreachable)"
  else
    if [[ "$(ktcp "$tip" 443)" == CLOSED ]]; then ok "#79 AC6 Keycloak's egress is Postgres only (an open in-cluster target is unreachable)"
    else bad "#79 AC6 Keycloak's egress is Postgres only: reached smoke-target:443"; fi
  fi
fi
# Every environment: an unlabelled probe can't reach either (its default-deny egress or their ingress).
if ((kc_ok == 0 || pg_ok == 0)); then echo "SKIP #79 AC6 an unlabelled probe can't reach Keycloak or Postgres (a control failed)"
elif [[ "$(tcp smoke-none keycloak 8080)" == CLOSED && "$(tcp smoke-none keycloak-postgres 5432)" == CLOSED ]]; then
  ok "#79 AC6 an unlabelled probe can't reach Keycloak or Postgres"
else bad "#79 AC6 an unlabelled probe can't reach Keycloak or Postgres: one is open"; fi

# ---------------------------------------------------------------- #140 Flux applies it
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
FK=keycloak JOB=keycloak-master-frontend-url
# AC1: dependsOn = deps and wait: true are flux_ready's (#138); here the timeout and that the
# inventory (what wait: true waits for) holds both Deployments and the Job.
got="$(k -n flux-system get kustomization $FK -o json 2>/dev/null | python3 -c 'import json, re, sys
d = json.load(sys.stdin); t = d["spec"].get("timeout", "")
m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", t) if t else None
secs = sum(int(x or 0) * f for x, f in zip(m.groups(), (3600, 60, 1))) if m else 0
ids = {e["id"] for e in d.get("status", {}).get("inventory", {}).get("entries", [])}
need = ["identity_keycloak_apps_Deployment", "identity_keycloak-postgres_apps_Deployment", "identity_'"$JOB"'_batch_Job"]
miss = [n for n in need if n not in ids]
print("ok" if secs >= 600 and not miss else "timeout %s, not in inventory: %s" % (t or "-", " ".join(miss) or "-"))' 2>&1)"
if [[ "$got" == ok ]]; then ok "#140 AC1 Kustomization $FK waits (timeout >= 10m) for both Deployments and Job $JOB"
else bad "#140 AC1 Kustomization $FK waits (timeout >= 10m) for both Deployments and Job $JOB: $got"; fi
# AC2: the admin URL comes from the Job, not an exec (#96 AC2 above checks its effect).
got="$(k -n $I get job $JOB -o jsonpath='{.status.conditions[?(@.type=="Complete")].status} {.metadata.annotations.kustomize\.toolkit\.fluxcd\.io/force}' 2>&1)"
if [[ "$got" == "True enabled" ]]; then ok "#140 AC2 Job $JOB is Complete and carries kustomize.toolkit.fluxcd.io/force: enabled"
else bad "#140 AC2 Job $JOB is Complete and carries kustomize.toolkit.fluxcd.io/force: enabled: got '$got'"; fi
if sed 's/#.*//' install.sh | grep -Eqw 'exec|kcadm.sh'; then bad "#140 AC2 install.sh has no exec into Keycloak: found one"
else ok "#140 AC2 install.sh has no exec into Keycloak"; fi
# The Job's logs (every attempt's pod) carry no token and not the admin password (compared inside the probe, which has
# it as KCP: the value never reaches this script).
# shellcheck disable=SC2016 # expanded by the probe's shell
got="$(k -n $I logs -l "job-name=$JOB" --tail=-1 --prefix 2>/dev/null | k -n $I exec -i smoke-kc -- sh -c '
  l="$(cat)"; [ -n "$l" ] || { echo empty; exit; }
  if printf "%s" "$l" | grep -qF -e "$KCP" -e access_token -e Bearer; then echo leak; else echo clean; fi' 2>&1)"
if [[ "$got" == clean ]]; then ok "#140 AC2 Job $JOB's log has no token and no admin password"
else bad "#140 AC2 Job $JOB's log has no token and no admin password: $got"; fi
# AC3: Flux applies whatever the Secrets and node args: the preflights are smoke checks, with
# their own messages; the Secret check still fails (pointing to #78) where the Secrets aren't.
if ! secrets_readable $I; then echo "SKIP #140 AC3 the owner's Secrets and check-secret*.sh ($SMOKE_NO_SECRETS)"
else
  if out="$(./check-secrets.sh $I 2>&1)"; then ok "#140 AC3 the owner's Secrets are present in $I ($out)"
  else bad "#140 AC3 the owner's Secrets are present in $I: $out"; fi
  if out="$(./check-secrets.sh tools 2>&1)"; then bad "#140 AC3 check-secrets.sh fails without the Secrets: passed in tools"
  elif ! grep -q '#78' <<<"$out"; then bad "#140 AC3 check-secrets.sh fails without the Secrets: message doesn't point to #78: $out"
  else ok "#140 AC3 check-secrets.sh fails without the Secrets and points to #78 (control: tools)"; fi
fi
if out="$(../agentgateway/check-nodeports.sh 2>&1)"; then ok "#140 AC3 every node binds NodePorts (30081) to loopback only"
else bad "#140 AC3 every node binds NodePorts (30081) to loopback only: $out"; fi
# AC4 + #138 AC6: flux_ready requests a new reconcile and waits for it at the same revision; it
# must restart nothing (pods, restarts, Deployment generations, the Job are all the same after).
state() {
  {
    k -n $I get pods -l 'app in (keycloak,keycloak-postgres)' --no-headers \
      -o custom-columns=N:.metadata.name,U:.metadata.uid,R:.status.containerStatuses[*].restartCount
    k -n $I get deploy keycloak keycloak-postgres --no-headers -o custom-columns=N:.metadata.name,G:.metadata.generation
    k -n $I get job $JOB --no-headers -o custom-columns=N:.metadata.name,U:.metadata.uid
  } 2>&1 | sort
}
before="$(state)"
flux_ready platform/keycloak || fail=1
after="$(state)"
if [[ "$(grep -c . <<<"$before")" -lt 5 ]]; then bad "#140 AC4 a reconcile at the same revision restarts nothing: incomplete state: $(xargs <<<"$before")"
elif [[ "$before" == "$after" ]]; then ok "#140 AC4 a reconcile at the same revision restarts nothing (same pods, restarts, generations, Job)"
else bad "#140 AC4 a reconcile at the same revision restarts nothing: before '$(xargs <<<"$before")' after '$(xargs <<<"$after")'"; fi

# ---------------------------------------------------------------- AC1 restart test (last)
# A client created now must survive a Postgres and then a Keycloak pod restart. e2e only (issue
# test notes): on the VM a deploy's rollout already restarts both.
# wait_new <app> <old pod>: a new Ready pod replaced the old one.
wait_new() {
  for _ in $(seq 1 90); do
    p="$(k -n $I get pods -l app="$1" -o jsonpath='{.items[*].metadata.name}' 2>/dev/null)"
    [[ -n "$p" && "$p" != *"$2"* ]] && break
    sleep 2
  done
  k -n $I wait pod -l app="$1" --for=condition=Ready --timeout=420s >/dev/null 2>&1
}
if ! e2e; then echo "SKIP #79 AC1 restart test (e2e only)"
else
delete_persist >/dev/null 2>&1 # leftover of an interrupted run
out="$(adm POST /lab-admin/clients '{"clientId":"smoke-persist","enabled":false,"publicClient":true,"standardFlowEnabled":false}')"
if [[ "$(code "$out")" != 201 ]]; then bad "#79 AC1 the realm survives Postgres and Keycloak restarts: couldn't create test client ($(code "$out") $(brief "$out"))"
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
  if [[ "$got" == 1 && "$realm" == True ]]; then ok "#79 AC1 realm lab-admin and a client created before survive a Postgres and a Keycloak restart"
  else bad "#79 AC1 realm lab-admin and a client created before survive a Postgres and a Keycloak restart: client count '$got', realm '$realm'"; fi
  delete_persist >/dev/null 2>&1 && PERSIST_CREATED=0
fi
fi

exit $fail
