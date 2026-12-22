#!/usr/bin/env bash
# Atlassian Rovo MCP behind lab-gateway at /mcp (ADR 0019): an MCP backend + HTTPRoute on
# the existing proxy. No pods of its own on the VM.
# Flux applies it: flux/ holds a Kustomization (dependsOn = deps, wait: true, health checks
# for the backend, route and policies) on manifests/, with ${cloudId} substituted from ConfigMap
# flux-system/lab-settings (ADR 0020). This script applies those Flux objects (the e2e
# overlay on k3d) and waits until they are Ready at the current revision. On the VM, lab-root
# applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../../scripts/lib/flux.sh
flux_installed || { echo "mcp-gateway: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# The tool allowlist: stop before changing anything if it lists a write tool outside ADR 0037's four.
./check-allowlist.sh
# e2e: the fake Secret, the Rovo stand-in and the fake site first; flux/e2e points the backend's
# target at the stand-in.
if [[ "$LAB_ENV" == e2e ]]; then
  # slice-ok: the Rovo stand-in answers with Contoso's fake issues (e2e only)
  k -n platform create configmap mcp-mock-jira --from-file=jira.json=../../../tenants/contoso/systems/fake-contoso/jira.json \
    --dry-run=client -o yaml | k apply --server-side --field-manager=lab-mcp-gateway -f - >/dev/null
  k apply --server-side --field-manager=lab-mcp-gateway -k e2e/ >/dev/null
  k apply --server-side --field-manager=lab-mcp-gateway -f e2e/lab-settings.yaml >/dev/null
  k -n platform rollout status deployment/mcp-mock --timeout=120s
  # The exchange client's secret: platform/identity/keycloak's e2e install made a random one in identity;
  # the gateway's copy must match it (re-synced every run, for --reuse). Piped, never printed.
  k -n identity get secret keycloak-gateway-exchange -o go-template='{{index .data "client-secret" | base64decode}}' |
    k -n platform create secret generic lab-gateway-exchange --from-file=client-secret=/dev/stdin \
      --dry-run=client -o yaml | k apply --server-side --field-manager=lab-mcp-gateway -f - >/dev/null
fi
# The Secrets and the site are the owner's. Flux applies regardless (without
# the site its build fails, naming lab-settings); fail here first with the message.
./check-secret.sh platform
./check-site.sh flux-system >/dev/null
flux_apply platform/ai-gateway/mcp-gateway
