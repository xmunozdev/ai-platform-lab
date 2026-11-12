#!/usr/bin/env bash
# oauth2-proxy in agents (#82, ADRs 0016, 0018): Keycloak login in front of Open WebUI, and
# public-gateway's route for code.lab.xmunoz.dev.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
NS=agents
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-oauth2-proxy -k "$1"; }
# e2e: the fake oauth2-proxy Secret and the smoke helper policy stand in for the owner's step.
if [[ "$LAB_ENV" == e2e ]]; then apply e2e/; fi
# The Secret is the owner's (#78): stop before changing anything if it is missing.
./check-secret.sh "$NS"
# NetworkPolicies come first in the same apply, so the pod starts inside them.
apply manifests
k -n "$NS" rollout status deployment/oauth2-proxy --timeout=180s
k -n platform wait httproute/public-gateway-code --timeout=120s \
  --for=jsonpath='{.status.parents[0].conditions[?(@.type=="ResolvedRefs")].status}'=True >/dev/null
