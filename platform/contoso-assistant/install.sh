#!/usr/bin/env bash
# The hosted contoso-assistant agent in agents (ADR 0032). Flux applies it: flux/ holds a
# Kustomization (dependsOn = deps, wait for the Deployment) on manifests/. This script applies
# those Flux objects (the e2e overlay on k3d) and waits until they are Ready at the current
# revision. On the VM, lab-root applies them and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "contoso-assistant: Flux applies it: install platform/flux first" >&2; exit 1; }
# e2e: the agent's client secret in agents, copied from platform/keycloak's e2e Secret in identity
# (re-synced every run, for --reuse; piped, never printed), and the smoke's outsider policy.
if [[ "$LAB_ENV" == e2e ]]; then
  k -n identity get secret keycloak-contoso-assistant -o go-template='{{index .data "client-secret" | base64decode}}' |
    k -n agents create secret generic contoso-assistant-client --from-file=client-secret=/dev/stdin \
      --dry-run=client -o yaml | k apply --server-side --field-manager=lab-contoso-assistant -f - >/dev/null
  k apply --server-side --field-manager=lab-contoso-assistant -f e2e/network-policies.yaml >/dev/null
fi
./check-secret.sh agents
flux_apply platform/contoso-assistant
