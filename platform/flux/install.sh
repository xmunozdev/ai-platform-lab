#!/usr/bin/env bash
# Flux source, kustomize and helm controllers (#136, ADR 0021): CRDs, RBAC, Deployments and their
# NetworkPolicies, then wait for the CRDs and the controllers. In e2e, the OCIRepository `lab` and
# the fixture Kustomization go in after the CRDs (they are Flux objects). On the VM, the deploy key
# Secret and clusters/vm (GitRepository lab, Kustomizations flux-system, lab-root) follow (#137).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# --force-conflicts: once Flux pulls main (#137) kustomize-controller applies the same manifests
# with its own field manager; ours must still win when this script (re)bootstraps Flux.
k apply --server-side --field-manager=lab-flux --force-conflicts -k manifests/ >/dev/null
mapfile -t crds < <(kubectl kustomize manifests | sed -n '/^kind: CustomResourceDefinition/,/^---/s/^  name: //p')
k wait --for=condition=Established --timeout=60s "${crds[@]/#/crd/}" >/dev/null
for d in source-controller kustomize-controller helm-controller; do
  k -n flux-system rollout status "deployment/$d" --timeout=180s >/dev/null
done
# Secret lab-git (#137): the read-only deploy key for GitRepository `lab`, generated here so the
# private key never leaves the machine running this script (the VM). Created once, never changed;
# only its public key is printed, for the owner to add in GitHub → Settings → Deploy keys.
GITHUB_FP="SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU" # docs.github.com, ed25519
if ! k -n flux-system get secret lab-git >/dev/null 2>&1; then
  command -v ssh-keygen >/dev/null || { echo "flux: ssh-keygen not found (install openssh-client)" >&2; exit 1; }
  fp="$(grep -v '^#' github-known-hosts | ssh-keygen -lf - | awk '{print $2}')"
  [[ "$fp" == "$GITHUB_FP" ]] || { echo "flux: github-known-hosts fingerprint $fp is not $GITHUB_FP" >&2; exit 1; }
  keydir="$(mktemp -d)"; chmod 700 "$keydir"
  trap 'rm -rf "$keydir"' EXIT
  ssh-keygen -q -t ed25519 -N '' -C "flux-lab-$LAB_ENV" -f "$keydir/identity"
  grep -v '^#' github-known-hosts >"$keydir/known_hosts"
  k -n flux-system create secret generic lab-git --from-file="$keydir/identity" \
    --from-file="$keydir/identity.pub" --from-file="$keydir/known_hosts" >/dev/null
  rm -rf "$keydir"
  echo "flux: created Secret lab-git (new key pair)"
fi
echo "flux: add this read-only deploy key in GitHub (Settings → Deploy keys, write access off), once:"
k -n flux-system get secret lab-git -o jsonpath='{.data.identity\.pub}' | base64 -d

if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-flux -k e2e/ >/dev/null
else
  # The VM root (#137): GitRepository lab + Kustomizations flux-system and lab-root. From then on
  # Flux reconciles the same objects from main; both sides apply identical content.
  k apply --server-side --field-manager=lab-flux --force-conflicts -k ../../clusters/vm >/dev/null
fi
echo "flux: controllers ready (${#crds[@]} CRDs)"
