#!/usr/bin/env bash
# takeover.sh before|after <dir> (#140 AC5): called by scripts/e2e.sh --takeover around the switch
# from the old install.sh to Flux. before: create user takeover-user in realm lab-admin and record
# its id in <dir>. after: the same user (same id) still exists; then delete it (the realm has no
# users in e2e, #79 AC3). Admin REST calls run in a labelled curl probe that gets the Secret as env:
# the value never reaches this script's output.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
step="${1:?before|after}" dir="${2:?dir}"
k() { kubectl --context "$KUBE_CONTEXT" -n identity "$@"; }
IMG=curlimages/curl:8.22.0
P=smoke-kc-takeover
sref() { echo '{"name":"'"$1"'","valueFrom":{"secretKeyRef":{"name":"keycloak-admin","key":"'"$2"'"}}}'; }
k delete pod $P --ignore-not-found --timeout=60s >/dev/null 2>&1
trap 'k delete pod $P --ignore-not-found --timeout=60s >/dev/null 2>&1' EXIT
k run $P --image=$IMG --restart=Never --labels="smoke=keycloak,lab.ai/keycloak-client=true" \
  --overrides='{"spec":{"terminationGracePeriodSeconds":1,"containers":[{"name":"c","image":"'$IMG'","command":["sleep","300"],"env":['"$(sref KCU username),$(sref KCP password)"'],"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}}]}}' >/dev/null
k wait pod/$P --for=condition=Ready --timeout=120s >/dev/null
sleep 10 # the policy controller programs a new pod (infra/k3s/README.md)
# adm <method> <path under /admin/realms/lab-admin> [json]: body, then the HTTP status.
adm() {
  # shellcheck disable=SC2016 # expanded by the probe's shell
  k exec $P -- sh -c '
    t="$(curl -sS -m 30 -d grant_type=password -d client_id=admin-cli --data-urlencode "username=$KCU" \
      --data-urlencode "password=$KCP" http://keycloak:8080/realms/master/protocol/openid-connect/token |
      sed -n "s/.*\"access_token\":\"\([^\"]*\)\".*/\1/p")"
    curl -sS -m 30 -X "$1" -w "\n%{http_code}" -H "Authorization: Bearer $t" -H "content-type: application/json" \
      ${3:+-d "$3"} "http://keycloak:8080/admin/realms/lab-admin$2"' adm "$@" 2>&1
}
user_id() { adm GET '/users?username=takeover-user&exact=true' | sed '$d' | python3 -c 'import json, sys
d = json.load(sys.stdin); print(d[0]["id"] if d else "")' 2>/dev/null; }
case "$step" in
  before)
    out="$(adm POST /users '{"username":"takeover-user","enabled":true,"email":"takeover-user@contoso.example"}')"
    id="$(user_id)"
    if [[ "$(tail -1 <<<"$out")" != 201 || -z "$id" ]]; then
      echo "FAIL #140 AC5 create takeover-user before the switch: $(tr '\n' ' ' <<<"$out" | cut -c1-160)"; exit 1
    fi
    echo "$id" >"$dir/keycloak-takeover-user"
    echo "takeover: created lab-admin user takeover-user ($id) the old way" ;;
  after)
    want="$(cat "$dir/keycloak-takeover-user" 2>/dev/null)" got="$(user_id)"
    [[ -n "$got" ]] && adm DELETE "/users/$got" >/dev/null
    if [[ -n "$want" && "$got" == "$want" ]]; then echo "ok #140 AC5 realm lab-admin and user takeover-user survived the switch to Flux (same id $got)"
    else echo "FAIL #140 AC5 user takeover-user survived the switch to Flux: before '$want', after '$got'"; exit 1; fi ;;
  *) echo "usage: takeover.sh before|after <dir>" >&2; exit 2 ;;
esac
