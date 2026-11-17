#!/usr/bin/env bash
# cert-manager in its own namespace (#80): NetworkPolicies and the Helm release (CRDs included).
# Issuers and Certificates live with the component that uses them (platform/public-gateway).
# Flux applies it (#138): flux/ holds a Kustomization (dependsOn = deps, wait: true) whose path
# release/ has manifests/ and the HelmRelease. This script applies those Flux objects (the e2e
# overlay on k3d) and waits until they are Ready at the current revision. On the VM, lab-root
# applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "cert-manager: Flux applies it (#138): install platform/flux first" >&2; exit 1; }
flux_apply platform/cert-manager
