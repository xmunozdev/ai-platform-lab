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
source ../../../scripts/lib/flux.sh
flux_installed || { echo "hosted-agents: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the smoke's outsider policy, and a generated signing key for the webhook workflow (kept across --reuse; never printed).
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-hosted-agents -f e2e/network-policies.yaml >/dev/null
  k -n agents get secret workflow-jira-triage-hook >/dev/null 2>&1 ||
    openssl rand -hex 32 | k -n agents create secret generic workflow-jira-triage-hook --from-file=secret=/dev/stdin >/dev/null
fi
flux_apply platform/agent-runtime/hosted-agents
