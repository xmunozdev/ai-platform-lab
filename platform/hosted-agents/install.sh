#!/usr/bin/env bash
# The hosted agents in agents (ADR 0032, 0035). Flux applies them: flux/ holds a Kustomization
# (dependsOn = deps, wait for the Deployments) on manifests/. This script applies those Flux
# objects (the e2e overlay on k3d) and waits until they are Ready at the current revision. On the
# VM, lab-root applies them and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "hosted-agents: Flux applies it: install platform/flux first" >&2; exit 1; }
# e2e: the smoke's outsider policy.
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-hosted-agents -f e2e/network-policies.yaml >/dev/null
fi
flux_apply platform/hosted-agents
