#!/usr/bin/env bash
# OpenTelemetry collector in observability (#13): NetworkPolicies, then the Helm release.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source ./chart.env
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-observability -k "$1"; }
# e2e: the fake grafana-cloud-otlp Secret (pointing at the Jaeger stand-in) stands in for the
# owner's step, so the VM config path runs unchanged.
if [[ "$LAB_ENV" == e2e ]]; then
  apply e2e/
  k -n "$NAMESPACE" rollout status deployment/jaeger --timeout=120s
fi
# The Secret is the owner's (#70): stop before changing anything if it is missing.
./check-secret.sh "$NAMESPACE"
# NetworkPolicies first, so the collector starts inside them.
apply manifests
# values-e2e.yaml: metrics to a debug exporter (the Jaeger stand-in stores traces only, #71).
values=(-f values.yaml); [[ -f "values-$LAB_ENV.yaml" ]] && values+=(-f "values-$LAB_ENV.yaml")
helm --kube-context "$KUBE_CONTEXT" upgrade --install "$RELEASE" "$CHART" --repo "$CHART_REPO" \
  --version "$CHART_VERSION" -n "$NAMESPACE" "${values[@]}" --rollback-on-failure --wait --timeout 5m
