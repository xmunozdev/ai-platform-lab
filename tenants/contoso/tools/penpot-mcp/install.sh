#!/usr/bin/env bash
# penpot-mcp MCP server in tools. Flux applies it: flux/ holds a Kustomization (dependsOn = deps,
# wait for the Deployment) whose path is manifests/. This script applies those Flux objects (the e2e
# overlay on k3d) and waits until they are Ready at the current revision. On the VM, lab-root
# applies them, the image comes from GHCR and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck source=scripts/lib/flux.sh
source ../../../../scripts/lib/flux.sh
flux_installed || { echo "penpot-mcp: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the Penpot stand-in, the fake token and the fake team id (e2e/); the image built from this tree
# as :e2e (the image the e2e Flux overlay patches in) and imported into k3d (IfNotPresent: never
# pulled). The build runs the tests.
if [[ "$LAB_ENV" == e2e ]]; then
  kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-penpot-mcp -k e2e/ >/dev/null
  kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-penpot-mcp -f e2e/lab-settings.yaml >/dev/null
  image=ghcr.io/xmunozdev/penpot-mcp:e2e
  k3d_image penpot-mcp "$image"
fi
# The Secret and the setting are the owner's: stop with the message before Flux fails on them.
./check-secret.sh tools
flux_apply tenants/contoso/tools/penpot-mcp
