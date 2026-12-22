#!/usr/bin/env bash
# agentgateway controller + Gateway lab-gateway + model aliases + laptop NodePort in platform
#. CRDs: platform/ai-gateway/agentgateway-crds.
# Flux applies it: flux/ holds a Kustomization (dependsOn = deps, healthChecks for the
# class, Gateway and proxy) whose path release/ has manifests/ and the HelmRelease. This script
# applies those Flux objects (the e2e overlay on k3d) and waits until they are Ready at the
# current revision. On the VM, lab-root applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../../scripts/lib/flux.sh
flux_installed || { echo "agentgateway: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: fake provider Secrets and the mock first; the e2e overlay points each concrete model's
# baseURL at the mock.
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-agentgateway -k e2e/ >/dev/null
  k -n platform rollout status deployment/llm-mock --timeout=120s
fi
# The provider Secrets are the owner's and the NodePort must never be public.
# Flux applies regardless (the loopback smoke check catches a public NodePort); fail here first.
./check-secrets.sh platform
./check-nodeports.sh
flux_apply platform/ai-gateway/agentgateway
