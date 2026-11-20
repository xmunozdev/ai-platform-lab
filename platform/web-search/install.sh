#!/usr/bin/env bash
# web-search MCP server + SearXNG in tools. Flux applies it: flux/ holds a Kustomization
# (dependsOn = deps, wait for the Deployments) whose path is manifests/. This script applies those
# Flux objects (the e2e overlay on k3d) and waits until they are Ready at the current revision.
# On the VM, lab-root applies them, the image comes from GHCR and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "web-search: Flux applies it: install platform/flux first" >&2; exit 1; }
# e2e: the SearXNG stand-in and smoke helper policies (e2e/); the image built from this tree as
# :e2e (the image the e2e Flux overlay patches in) and imported into k3d (IfNotPresent: never
# pulled). The build runs the tests.
if [[ "$LAB_ENV" == e2e ]]; then
  kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-web-search -k e2e/ >/dev/null
  image=ghcr.io/xmunozdev/web-search:e2e
  docker build -q -f app/Dockerfile -t "$image" ../.. >/dev/null
  k3d image import -c "${KUBE_CONTEXT#k3d-}" "$image" >/dev/null 2>&1
fi
flux_apply platform/web-search
