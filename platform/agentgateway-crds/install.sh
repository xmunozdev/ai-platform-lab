#!/usr/bin/env bash
# Gateway API CRDs (standard channel, vendored) + the agentgateway CRDs chart (#10).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source ./chart.env
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# Server-side: the CRDs are too big for client-side apply's last-applied annotation.
k apply --server-side --field-manager=lab-agentgateway-crds -k manifests/
# OCI chart, so no --repo. --rollback-on-failure is Helm 4's --atomic.
helm --kube-context "$KUBE_CONTEXT" upgrade --install "$RELEASE" "$CHART" --version "$CHART_VERSION" \
  -n "$NAMESPACE" --rollback-on-failure --wait --timeout 5m
# Every CRD from both sources must be served before the controller (platform/agentgateway) starts.
mapfile -t crds < <(sed -n 's/^  name: \([a-z]*\.gateway\.networking\.k8s\.io\)$/\1/p' manifests/gateway-api-*.yaml)
crds+=(agentgatewaybackends.agentgateway.dev agentgatewaymodels.agentgateway.dev
  agentgatewayparameters.agentgateway.dev agentgatewaypolicies.agentgateway.dev)
for crd in "${crds[@]}"; do k wait --for=condition=Established --timeout=60s "crd/$crd" >/dev/null; done
