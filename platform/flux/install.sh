#!/usr/bin/env bash
# Flux source, kustomize and helm controllers (#136, ADR 0021): CRDs, RBAC, Deployments and their
# NetworkPolicies, then wait for the CRDs and the controllers. In e2e, the OCIRepository `lab` and
# the fixture Kustomization go in after the CRDs (they are Flux objects). The VM's GitRepository
# `lab` is not applied here: the owner bootstraps clusters/vm once (#137).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# --force-conflicts: after the bootstrap (#137) kustomize-controller applies the same manifests
# with its own field manager; ours must still win while deploy.sh installs Flux.
k apply --server-side --field-manager=lab-flux --force-conflicts -k manifests/ >/dev/null
mapfile -t crds < <(kubectl kustomize manifests | sed -n '/^kind: CustomResourceDefinition/,/^---/s/^  name: //p')
k wait --for=condition=Established --timeout=60s "${crds[@]/#/crd/}" >/dev/null
for d in source-controller kustomize-controller helm-controller; do
  k -n flux-system rollout status "deployment/$d" --timeout=180s >/dev/null
done
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-flux -k e2e/ >/dev/null
fi
echo "flux: controllers ready (${#crds[@]} CRDs)"
