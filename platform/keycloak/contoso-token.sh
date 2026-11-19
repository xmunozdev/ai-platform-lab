# shellcheck shell=bash
# Sourced by smokes that call lab-gateway's `http` listener (#22): realm contoso access tokens for
# Marta (Ana and Luis on request). The real client lab-cli needs a browser, so ct_start copies
# it (same scope mappings and audience mapper) as a public direct-grant client, through the
# admin API from a probe in identity
# that holds the admin and the users' passwords as Secret env. Tokens are captured into variables,
# never printed. Needs the caller's k(); smokes run on k3d only (ADR 0022).
#
#   ct_start <tag>           probe smoke-ct-<tag>; clients smoke-gw-<tag> (5 min) and -short (10 s)
#   ct_refresh               CT_TOKEN = a token for smoke-gw-<tag>, re-minted after 240 s (cached
#                            in a 0600 temp file, so calls from $(...) subshells share it)
#   ct_mint [short] [user]   prints a fresh token (the 10 s client with "short"; user marta (default),
#                            ana or luis)
#   ct_login [user]          prints "<access token> <refresh token>" (5 min client, password grant)
#   ct_renew <refresh token> prints the access token of a refresh_token grant (roles re-read)
#   ct_role add|remove <user> <realm role>   changes the user's realm role mapping
#   ct_stop                  deletes the clients and the probe (call it from the EXIT trap)
CT_TAG="" CT_FILE="" CT_TOKEN=""
ct_spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
ct_sref() { echo '{"name":"'"$1"'","valueFrom":{"secretKeyRef":{"name":"'"$2"'","key":"'"$3"'"}}}'; }
# ct_sh <script> [args]: runs in the probe with KC, KCU, KCP, MA set; $AT is a master admin token.
ct_sh() {
  local s="$1"; shift
  # shellcheck disable=SC2016 # expanded by the probe's shell
  k -n identity exec "smoke-ct-$CT_TAG" -- sh -c 'AT="$(curl -sS -m 30 -d grant_type=password -d client_id=admin-cli \
    --data-urlencode "username=$KCU" --data-urlencode "password=$KCP" "$KC/realms/master/protocol/openid-connect/token" |
    sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p")"; '"$s" ct "$@" 2>&1
}
ct_adm() { # <method> <path under /admin/realms/contoso> [json]
  # shellcheck disable=SC2016
  ct_sh 'if [ -n "$3" ]; then curl -sS -m 30 -X "$1" -H "Authorization: Bearer $AT" -H "content-type: application/json" -d "$3" "$KC/admin/realms/contoso$2"
    else curl -sS -m 30 -X "$1" -H "Authorization: Bearer $AT" "$KC/admin/realms/contoso$2"; fi' "$1" "$2" "${3:-}"
}
ct_delete_clients() {
  local c id
  for c in "smoke-gw-$CT_TAG" "smoke-gw-$CT_TAG-short"; do
    id="$(ct_adm GET "/clients?clientId=$c" | python3 -c 'import json, sys
try: print(json.load(sys.stdin)[0]["id"])
except Exception: pass')"
    [[ -n "$id" ]] && ct_adm DELETE "/clients/$id" >/dev/null
  done
  return 0
}
ct_start() {
  CT_TAG="$1"
  CT_FILE="$(mktemp)"
  local env lc roles c life id
  env="[{\"name\":\"KC\",\"value\":\"http://keycloak:8080\"},$(ct_sref KCU keycloak-admin username),$(ct_sref KCP keycloak-admin password),$(ct_sref MA keycloak-contoso-users marta),$(ct_sref AN keycloak-contoso-users ana),$(ct_sref LU keycloak-contoso-users luis)]"
  k -n identity delete pod "smoke-ct-$CT_TAG" --ignore-not-found --timeout=60s >/dev/null 2>&1
  k -n identity run "smoke-ct-$CT_TAG" --image=curlimages/curl:8.22.0 --restart=Never --labels="smoke=contoso-token,lab.ai/keycloak-client=true" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"containers":[{"name":"c","image":"curlimages/curl:8.22.0","command":["sleep","1800"],"env":'"$env"','"$ct_spec"'}]}}' >/dev/null 2>&1
  k -n identity wait "pod/smoke-ct-$CT_TAG" --for=condition=Ready --timeout=120s >/dev/null 2>&1 || return 1
  sleep 10 # the policy controller programs a new pod (infra/k3s/README.md)
  ct_delete_clients # leftovers of an interrupted run
  lc="$(ct_adm GET "/clients?clientId=lab-cli")"
  roles="$(ct_adm GET "/clients/$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])[0]["id"])' "$lc")/scope-mappings/realm")"
  for c in "smoke-gw-$CT_TAG:300" "smoke-gw-$CT_TAG-short:10"; do
    life="${c##*:}"; c="${c%:*}"
    ct_adm POST /clients "$(python3 -c 'import json, sys
d = json.loads(sys.argv[1])[0]
d = {k: v for k, v in d.items() if k not in ("id", "protocolMappers")}
d.update(clientId=sys.argv[2], directAccessGrantsEnabled=True, standardFlowEnabled=False, redirectUris=[], webOrigins=[],
         protocolMappers=[{k: v for k, v in m.items() if k != "id"} for m in json.loads(sys.argv[1])[0].get("protocolMappers", [])])
d.setdefault("attributes", {})["access.token.lifespan"] = sys.argv[3]
print(json.dumps(d))' "$lc" "$c" "$life")" >/dev/null
    id="$(ct_adm GET "/clients?clientId=$c" | python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["id"])' 2>/dev/null)"
    [[ -n "$id" ]] || return 1
    ct_adm POST "/clients/$id/scope-mappings/realm" "$roles" >/dev/null
  done
}
ct_mint() {
  local c="smoke-gw-$CT_TAG${1:+-short}"
  # shellcheck disable=SC2016
  ct_sh 'case "$2" in ana) PW="$AN" ;; luis) PW="$LU" ;; *) PW="$MA" ;; esac
    curl -sS -m 30 -d grant_type=password -d client_id="$1" -d scope=openid --data-urlencode username="$2" \
    --data-urlencode "password=$PW" "$KC/realms/contoso/protocol/openid-connect/token" |
    sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p"' "$c" "${2:-marta}"
}
ct_login() {
  # shellcheck disable=SC2016
  ct_sh 'case "$2" in ana) PW="$AN" ;; luis) PW="$LU" ;; *) PW="$MA" ;; esac
    curl -sS -m 30 -d grant_type=password -d client_id="$1" -d scope=openid --data-urlencode username="$2" \
    --data-urlencode "password=$PW" "$KC/realms/contoso/protocol/openid-connect/token"' "smoke-gw-$CT_TAG" "${1:-marta}" |
    python3 -c 'import json, sys
try: m = json.load(sys.stdin); print(m["access_token"], m["refresh_token"])
except Exception: pass'
}
ct_renew() {
  # shellcheck disable=SC2016
  ct_sh 'curl -sS -m 30 -d grant_type=refresh_token -d client_id="$1" --data-urlencode "refresh_token=$2" \
    "$KC/realms/contoso/protocol/openid-connect/token" | sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p"' \
    "smoke-gw-$CT_TAG" "$1"
}
ct_role() { # add|remove <user> <role>; fails if the user or role isn't found
  local uid role
  uid="$(ct_adm GET "/users?username=$2&exact=true" | python3 -c 'import json, sys
try: print(json.load(sys.stdin)[0]["id"])
except Exception: pass')"
  role="$(ct_adm GET "/roles/$3" | python3 -c 'import json, sys
try: r = json.load(sys.stdin); print(json.dumps([{"id": r["id"], "name": r["name"]}]))
except Exception: pass')"
  [[ -n "$uid" && -n "$role" ]] || return 1
  ct_adm "$([[ "$1" == add ]] && echo POST || echo DELETE)" "/users/$uid/role-mappings/realm" "$role" >/dev/null
}
ct_refresh() {
  if [[ ! -s "$CT_FILE" ]] || (($(date +%s) - $(stat -c %Y "$CT_FILE") > 240)); then ct_mint >"$CT_FILE"; fi
  # shellcheck disable=SC2034 # read by the sourcing smoke
  CT_TOKEN="$(cat "$CT_FILE")"
}
ct_stop() {
  [[ -n "$CT_TAG" ]] || return 0
  rm -f "$CT_FILE"
  ct_delete_clients >/dev/null 2>&1
  k -n identity delete pod "smoke-ct-$CT_TAG" --ignore-not-found --timeout=60s >/dev/null 2>&1
  return 0
}
