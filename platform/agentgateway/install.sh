#!/usr/bin/env bash
# agentgateway controller + Gateway lab-gateway + model aliases + laptop NodePort in platform
# (#10, #50, #51).
# CRDs: platform/agentgateway-crds.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source ./chart.env
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-agentgateway -k "$1"; }
# e2e: fake provider Secrets and the mock first; the models then come from e2e/overlay, which is
# manifests/ with each concrete model's baseURL pointed at the mock (#50 AC6).
manifests=manifests
if [[ "$LAB_ENV" == e2e ]]; then
  apply e2e/
  k -n "$NAMESPACE" rollout status deployment/llm-mock --timeout=120s
  manifests=e2e/overlay
fi
# The provider Secrets are the owner's (#9): stop before changing anything if one is missing.
./check-secrets.sh "$NAMESPACE"
# The NodePort must never be public: stop unless k3s binds NodePorts to loopback (#51, #52).
./check-nodeports.sh
# NetworkPolicies first, so the pods start inside them; the Gateway waits for the controller.
apply "$manifests"
# OCI chart, so no --repo. --rollback-on-failure is Helm 4's --atomic.
helm --kube-context "$KUBE_CONTEXT" upgrade --install "$RELEASE" "$CHART" --version "$CHART_VERSION" \
  -n "$NAMESPACE" -f values.yaml --rollback-on-failure --wait --timeout 5m
k wait gatewayclass/agentgateway --for=condition=Accepted --timeout=120s >/dev/null
k -n "$NAMESPACE" wait gateway/lab-gateway --for=condition=Programmed --timeout=120s >/dev/null
# The controller creates the proxy Deployment; wait for it to exist, then to roll out.
for _ in $(seq 1 60); do k -n "$NAMESPACE" get deployment lab-gateway >/dev/null 2>&1 && break; sleep 2; done
k -n "$NAMESPACE" rollout status deployment/lab-gateway --timeout=180s
