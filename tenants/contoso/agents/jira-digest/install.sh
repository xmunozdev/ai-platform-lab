#!/usr/bin/env bash
# The jira-digest agent (kagent) and its token proxy in agents. Flux applies it: flux/ holds a
# Kustomization (dependsOn = deps, wait: true) on manifests/. This script applies those Flux
# objects (the e2e overlay on k3d) and waits until they are Ready at the current revision. On the
# VM, lab-root applies them and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../../../scripts/lib/flux.sh
flux_installed || { echo "jira-digest: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the agent's client secret in agents, copied from platform/identity/keycloak's e2e Secret in identity
# (re-synced every run, for --reuse; piped, never printed), and the smoke's outsider policy.
if [[ "$LAB_ENV" == e2e ]]; then
  k -n identity get secret jira-digest-agent-client -o go-template='{{index .data "client-secret" | base64decode}}' |
    k -n agents create secret generic jira-digest-agent-client --from-file=client-secret=/dev/stdin \
      --dry-run=client -o yaml | k apply --server-side --field-manager=lab-jira-digest -f - >/dev/null
  k apply --server-side --field-manager=lab-jira-digest -f e2e/network-policies.yaml >/dev/null
fi
./check-secret.sh agents
flux_apply tenants/contoso/agents/jira-digest
