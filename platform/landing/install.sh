#!/usr/bin/env bash
# Landing page in portal: nginx serving the page gen.py writes, and public-gateway's route for
# lab.xmunoz.dev. Flux applies it: flux/ holds a Kustomization (dependsOn = deps, wait for the
# Deployment and the route's ResolvedRefs) whose path is manifests/. This script applies those Flux
# objects (the e2e overlay on k3d) and waits until they are Ready at the current revision. On the
# VM, lab-root applies them and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "landing: Flux applies it: install platform/flux first" >&2; exit 1; }
# e2e: a fake Grafana URL in lab-settings (the owner's value on the VM).
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-landing -f e2e/lab-settings.yaml >/dev/null
fi
# The value is the owner's. Without it Flux's build fails (naming lab-settings); fail here first.
url="$(k -n flux-system get configmap lab-settings -o jsonpath='{.data.grafanaUrl}' 2>/dev/null || true)"
[[ "$url" == https://* ]] || {
  echo "landing: ConfigMap flux-system/lab-settings needs key grafanaUrl (https://…), see platform/landing/README.md" >&2
  exit 1
}
flux_apply platform/landing
