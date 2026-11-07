#!/usr/bin/env bash
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
[[ "$LAB_ENV" == e2e ]] || { echo "e2e-hello is a test fixture; never deployed" >&2; exit 1; }
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# Normally infra/k3s owns namespaces; the fixture must also run without it.
k create namespace tools --dry-run=client -o yaml | k apply --server-side -f - >/dev/null
k apply --server-side -k manifests/
k -n tools rollout status deployment/hello --timeout=120s
