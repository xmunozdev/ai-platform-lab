#!/usr/bin/env bash
# guard webhook in platform. Flux applies it: flux/ holds a Kustomization (dependsOn = deps, wait for
# the Deployment) whose path is manifests/. This script applies those Flux objects (the e2e overlay
# on k3d) and waits until they are Ready at the current revision. On the VM, lab-root applies them
# and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck source=scripts/lib/flux.sh
source ../../../scripts/lib/flux.sh
flux_installed || { echo "guardrails: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the smoke's control pod policy (e2e/) first.
if [[ "$LAB_ENV" == e2e ]]; then
  kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-guardrails -k e2e/ >/dev/null
fi
flux_apply platform/ai-gateway/guardrails
