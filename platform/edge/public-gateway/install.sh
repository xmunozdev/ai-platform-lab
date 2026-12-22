#!/usr/bin/env bash
# Gateway public-gateway in platform (ADR 0016): the lab's only public entry, on :80/:443
# with a Let's Encrypt certificate (cert-manager HTTP-01), serving realm lab-admin's login only.
# Flux applies it: flux/ holds a Kustomization (dependsOn = deps, healthChecks for the
# Gateway, the proxy and the certificate) whose path is manifests/. This script applies those Flux
# objects (the e2e overlay on k3d) and waits until they are Ready at the current revision. On the
# VM, lab-root applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../../scripts/lib/flux.sh
flux_installed || { echo "public-gateway: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the stand-ins go in before the Flux objects, which wait for the certificate.
# Pebble (ACME stand-in; the e2e overlay points the Certificate at it), and the public names
# resolve to the LoadBalancer IP, as DNS resolves them to the VM, so Pebble and cert-manager's
# self-check take the internet's path: node IP, ServiceLB, listener. On this one-node cluster,
# ServiceLB's IP is the node's InternalIP, known before the Service exists. k3s's CoreDNS loads
# coredns-custom/*.server (reload within ~1 min); until then the self-check fails and retries, and
# Pebble is only asked to validate after it passes.
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-public-gateway -k e2e/ >/dev/null
  k -n cert-manager rollout status deployment/pebble --timeout=120s
  ip="$(k get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"
  [[ -n "$ip" ]] || { echo "public-gateway: the node has no InternalIP" >&2; exit 1; }
  names="auth.lab.xmunoz.dev code.lab.xmunoz.dev hub.lab.xmunoz.dev api.lab.xmunoz.dev lab.xmunoz.dev"
  printf '%s:53 {\n  hosts {\n    %s %s\n  }\n}\n' "${names// /:53 }" "$ip" "$names" |
    k -n kube-system create configmap coredns-custom --from-file=public-gateway.server=/dev/stdin \
      --dry-run=client -o yaml | k apply --server-side --field-manager=lab-public-gateway -f - >/dev/null
fi
# Ready = Programmed, proxy Available, certificate Ready (first issuance: HTTP-01 through the proxy).
flux_apply platform/edge/public-gateway 660
