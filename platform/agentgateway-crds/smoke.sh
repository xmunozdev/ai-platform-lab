#!/usr/bin/env bash
# #10 AC1: Gateway API CRDs (standard channel, pinned) and the agentgateway-crds chart are installed.
# AC2-AC8 are in platform/agentgateway/smoke.sh.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
# shellcheck disable=SC1091
source ./chart.env
GWAPI=v1.6.3 # keep in sync with manifests/gateway-api-*.yaml

if out="$(k get crd agentgatewaymodels.agentgateway.dev -o name 2>&1)"; then
  ok "AC1 kubectl get crd agentgatewaymodels.agentgateway.dev succeeds"
else bad "AC1 kubectl get crd agentgatewaymodels.agentgateway.dev succeeds: $out"; fi

# Every Gateway API CRD in the vendored file is served, from the pinned standard bundle.
mapfile -t gw < <(sed -n 's/^  name: \([a-z]*\.gateway\.networking\.k8s\.io\)$/\1/p' manifests/gateway-api-*.yaml)
wrong=()
for crd in "${gw[@]}"; do
  got="$(k get crd "$crd" -o jsonpath='{.metadata.annotations.gateway\.networking\.k8s\.io/bundle-version}/{.metadata.annotations.gateway\.networking\.k8s\.io/channel}' 2>&1)"
  [[ "$got" == "$GWAPI/standard" ]] || wrong+=("$crd=$got")
done
if ((${#gw[@]} == 10 && ${#wrong[@]} == 0)); then
  ok "AC1 the 10 Gateway API CRDs are installed from $GWAPI standard channel"
else bad "AC1 the 10 Gateway API CRDs are installed from $GWAPI standard channel: ${#gw[@]} in file, wrong: ${wrong[*]:-none}"; fi

got="$(helm_list "$NAMESPACE" "$RELEASE")"
if grep -q "\"chart\":\"agentgateway-crds-$CHART_VERSION\"" <<<"$got" && grep -q '"status":"deployed"' <<<"$got"; then
  ok "AC1 Helm release $RELEASE is chart agentgateway-crds-$CHART_VERSION, deployed"
else bad "AC1 Helm release $RELEASE is chart agentgateway-crds-$CHART_VERSION, deployed: $got"; fi

# #138 AC6: Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/agentgateway-crds || fail=1

exit $fail
