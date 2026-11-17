#!/usr/bin/env bash
# OpenTelemetry collector in observability (#13): NetworkPolicies, the ReferenceGrant and the Helm
# release. Flux applies it (#139): flux/ holds a Kustomization (dependsOn = deps, wait: true) whose
# path release/ has manifests/ and the HelmRelease. This script applies those Flux objects (the
# e2e overlay on k3d) and waits until they are Ready at the current revision. On the VM, lab-root
# applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "observability: Flux applies it (#139): install platform/flux first" >&2; exit 1; }
# e2e: the fake grafana-cloud-otlp Secret (pointing at the Jaeger stand-in) stands in for the
# owner's step, so the VM config path runs unchanged.
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-observability -k e2e/ >/dev/null
  k -n observability rollout status deployment/jaeger --timeout=120s
fi
# The Secret is the owner's (#70). Flux applies regardless; without it the release can't start
# and the HelmRelease is not Ready. Fail here first with the clear message (smoke repeats it).
./check-secret.sh observability
flux_apply platform/observability
