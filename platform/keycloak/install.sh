#!/usr/bin/env bash
# Keycloak + its Postgres in identity, realm lab-admin (#79, ADR 0016).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
NS=identity
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-keycloak -k "$1"; }
# e2e: the fake Secrets and the smoke helper policies stand in for the owner's step.
if [[ "$LAB_ENV" == e2e ]]; then apply e2e/; fi
# The Secrets are the owner's (#78): stop before changing anything if one is missing.
./check-secrets.sh "$NS"
# NodePort 30081 must answer on the VM's loopback only (#51, ADR 0012).
../agentgateway/check-nodeports.sh
# NetworkPolicies come in the same apply, so the pods start inside them.
apply manifests
k -n "$NS" rollout status deployment/keycloak-postgres --timeout=180s
k -n "$NS" rollout status deployment/keycloak --timeout=420s
# The admin console signs in through realm master. KC_HOSTNAME_ADMIN moves only the console and the
# admin API; master's own endpoints would stay on KC_HOSTNAME, where the console's 3p-cookie
# iframe times out (#96). Pin master to the tunnel. Runs as the bootstrap admin inside the pod:
# kcadm reads the password from KC_CLI_PASSWORD, so it is never on a command line. Idempotent.
# shellcheck disable=SC2016 # expanded by the pod's bash
k -n "$NS" exec deploy/keycloak -c keycloak -- bash -c '
  set -euo pipefail
  kc=/opt/keycloak/bin/kcadm.sh cfg=/tmp/kcadm-install.config
  trap '\''rm -f "$cfg"'\'' EXIT # holds the admin tokens
  KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" $kc config credentials --config "$cfg" \
    --server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME"
  $kc update realms/master --config "$cfg" -s attributes.frontendUrl=http://localhost:8081
  echo "realm master: frontendUrl http://localhost:8081 (admin console via the tunnel)"'
