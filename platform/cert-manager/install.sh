#!/usr/bin/env bash
# cert-manager in its own namespace (#80): NetworkPolicies, then the Helm release (CRDs included).
# Issuers and Certificates live with the component that uses them (platform/public-gateway).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source ./chart.env
# NetworkPolicies first, so the pods start inside them.
kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-cert-manager -k manifests/
# OCI chart, so no --repo. --rollback-on-failure is Helm 4's --atomic. --wait includes the
# startupapicheck Job, which proves the webhook answers.
helm --kube-context "$KUBE_CONTEXT" upgrade --install "$RELEASE" "$CHART" --version "$CHART_VERSION" \
  -n "$NAMESPACE" -f values.yaml --rollback-on-failure --wait --timeout 5m
