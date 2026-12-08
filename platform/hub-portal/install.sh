#!/usr/bin/env bash
# Hub portal in portal (ADR 0029): oauth2-proxy + the portal app, public-gateway's route for
# hub.lab.xmunoz.dev. Flux applies it: flux/ holds a Kustomization (dependsOn = deps, wait for
# the Deployment and the route's ResolvedRefs) whose path is manifests/. This script applies those
# Flux objects (the e2e overlay on k3d) and waits until they are Ready at the current revision. On
# the VM, lab-root applies them, the image comes from GHCR and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
NS=portal
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "hub-portal: Flux applies it: install platform/flux first" >&2; exit 1; }
# e2e: the fake Secrets, a stand-in Agent and ModelConfig (no kagent controller), and the image
# built from this tree as :e2e (the image the e2e Flux overlay patches in), imported into k3d
# (IfNotPresent: never pulled). The build runs the unit tests.
if [[ "$LAB_ENV" == e2e ]]; then
  # The GitHub stand-in's main: this checkout's files the forms read (before the stand-in mounts them).
  repo="$(mktemp -d)"
  trap 'rm -rf "$repo"' EXIT
  python3 e2e/repo-fixtures.py "$repo"
  k -n "$NS" create configmap api-mock-repo --from-file="$repo" --dry-run=client -o yaml \
    | k apply --server-side --force-conflicts --field-manager=lab-hub-portal -f - >/dev/null
  k apply --server-side --field-manager=lab-hub-portal -k e2e/ >/dev/null
  # A fake GitHub App key, made here so no private key is in Git (installation 4242 = the stand-in's).
  if ! k -n "$NS" get secret hub-portal-github >/dev/null 2>&1; then
    key="$(openssl genrsa 2048)"
    [[ "$key" == *"PRIVATE KEY"* ]] || { echo "hub-portal: openssl made no key for the e2e GitHub App" >&2; exit 1; }
    k -n "$NS" create secret generic hub-portal-github --from-literal=app-id=1 --from-literal=installation-id=4242 \
      --from-literal=private-key="$key" >/dev/null
  fi
  image=ghcr.io/xmunozdev/hub-portal:e2e
  docker build -q -f app/Dockerfile -t "$image" ../.. >/dev/null
  node="k3d-${KUBE_CONTEXT#k3d-}-server-0"
  out="$(k3d image import -c "${KUBE_CONTEXT#k3d-}" "$image" 2>&1)" || true
  if ! docker exec "$node" crictl inspecti "$image" >/dev/null 2>&1; then
    echo "hub-portal: $image is not on $node after k3d image import:" >&2
    tail -n 5 <<<"$out" >&2
    exit 1
  fi
fi
# The Secret is the owner's. Flux applies regardless (on the VM the pod then never gets Ready);
# fail here first with the message.
./check-secret.sh "$NS"
flux_apply platform/hub-portal
