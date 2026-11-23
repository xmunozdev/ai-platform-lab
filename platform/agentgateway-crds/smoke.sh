#!/usr/bin/env bash
# The agentgateway CRDs are served. What they enable is proven in platform/agentgateway/smoke.sh.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }

if out="$(k get crd agentgatewaymodels.agentgateway.dev -o name 2>&1)"; then
  ok "kubectl get crd agentgatewaymodels.agentgateway.dev succeeds"
else bad "kubectl get crd agentgatewaymodels.agentgateway.dev succeeds: $out"; fi

# Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/agentgateway-crds || fail=1

exit $fail
