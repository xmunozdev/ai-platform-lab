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
