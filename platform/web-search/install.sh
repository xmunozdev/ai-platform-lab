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
  node="k3d-${KUBE_CONTEXT#k3d-}-server-0"
  out="$(k3d image import -c "${KUBE_CONTEXT#k3d-}" "$image" 2>&1)" || true
  # A failed import (e.g. a full node disk) would otherwise surface only as ImagePullBackOff
  # after Flux's timeout: check the image is on the node and say why if not.
  if ! docker exec "$node" crictl inspecti "$image" >/dev/null 2>&1; then
    echo "web-search: $image is not on $node after k3d image import:" >&2
    tail -n 5 <<<"$out" >&2
    docker exec "$node" df -h /var/lib/rancher 2>&1 | tail -n 1 >&2
    exit 1
  fi
fi
flux_apply platform/web-search
