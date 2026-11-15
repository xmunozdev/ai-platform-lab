# shellcheck shell=bash
# Flux-managed components (#138, ADR 0021; k8s-component skill, "Flux"). Sourced by their
# install.sh (flux_apply) and smoke.sh (flux_ready). Needs KUBE_CONTEXT and LAB_ENV.
#   e2e: the Flux objects come from <c>/flux/e2e and read OCIRepository `lab` (the pushed tree).
#   vm:  lab-root applies <c>/flux from GitRepository `lab` (main); deploy.sh skips install.sh.

FLUX_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_fk() { kubectl --context "$KUBE_CONTEXT" -n flux-system "$@"; }

# Flux object name of a component: infra/k3s -> infra-k3s, platform/cert-manager -> cert-manager.
flux_name() { local c="${1%/}"; c="${c#platform/}"; echo "${c//\//-}"; }

# True when the Flux CRDs are on the cluster (platform/flux is installed).
flux_installed() { kubectl --context "$KUBE_CONTEXT" get crd kustomizations.kustomize.toolkit.fluxcd.io >/dev/null 2>&1; }

# The revision every Flux object of the lab must reach, as a substring of its revision:
#   e2e: @<digest> the k3d registry serves for lab:e2e now (scripts/e2e.sh pushed it);
#   vm:  main@sha1:$LAB_REVISION (deploy.sh exports the commit it deploys). If GitRepository lab
#        doesn't reach it in 2 min (main moved on, or a rollback), lab's current revision.
flux_expected_rev() {
  if [[ -n "${LAB_FLUX_REV:-}" ]]; then echo "$LAB_FLUX_REV"; return 0; fi # deploy.sh resolved it once
  if [[ "${LAB_ENV:?}" == e2e ]]; then
    local d
    d="$(curl -fsS --noproxy '*' -o /dev/null -D - -H 'Accept: application/vnd.oci.image.manifest.v1+json' \
      "http://${E2E_REGISTRY:-127.0.0.1:5055}/v2/lab/manifests/e2e" 2>/dev/null |
      tr -d '\r' | sed -n 's/^[Dd]ocker-[Cc]ontent-[Dd]igest: //p')"
    [[ "$d" == sha256:* ]] && echo "@$d"
    return 0
  fi
  local want="main@sha1:${LAB_REVISION:-}" got i
  for i in $(seq 1 24); do
    got="$(_fk get gitrepository lab -o jsonpath='{.status.artifact.revision}' 2>/dev/null)"
    [[ -z "${LAB_REVISION:-}" || "$got" == "$want" ]] && break
    ((i % 3 == 1)) && _fk annotate --overwrite gitrepository/lab "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1
    sleep 5
  done
  [[ -n "${LAB_REVISION:-}" && "$got" != "$want" ]] && echo "flux: lab is at '$got', not $want; checking that" >&2
  echo "$got"
}

# Wait up to <seconds> for Kustomization <name> to be Ready on its current spec at a revision
# containing <rev>, after a reconcile requested here: so what follows sees an apply by the
# kustomize-controller running now (with its current --override-manager flags), not an old one.
# Re-requests every 15 s (same token), and nudges lab-root, which creates <name> on the VM.
flux_wait() {
  local name="$1" secs="$2" rev="$3" i got token
  token="$(date +%s%N)"
  for i in $(seq 1 "$secs"); do
    ((i % 15 == 1)) && _fk annotate --overwrite "kustomization/$name" "reconcile.fluxcd.io/requestedAt=$token" >/dev/null 2>&1
    ((i % 15 == 1 && i > 1)) && _fk annotate --overwrite kustomization/lab-root "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1
    got="$(_fk get kustomization "$name" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status} {.metadata.generation}/{.status.observedGeneration} {.status.lastHandledReconcileAt} {.status.lastAppliedRevision}' 2>/dev/null)"
    if [[ "$got" =~ ^True\ ([0-9]+)/([0-9]+)\ ([0-9]+)\ (.*)$ && "${BASH_REMATCH[1]}" == "${BASH_REMATCH[2]}" &&
      "${BASH_REMATCH[3]}" == "$token" && -n "$rev" && "${BASH_REMATCH[4]}" == *"$rev"* ]]; then
      echo "${BASH_REMATCH[4]}"; return 0
    fi
    sleep 1
  done
  echo "${got:-not found}: $(_fk get kustomization "$name" -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}' 2>&1)"
  return 1
}

# install.sh of a Flux-managed component <c>: apply its Flux objects (e2e overlay on k3d), then
# wait up to [seconds] (default 600; match a longer Kustomization timeout) until they are Ready at
# the current revision. Flux objects carry their own namespace.
flux_apply() {
  local c="${1%/}" secs="${2:-600}" dir rev out
  dir="$LAB_ROOT_FLUX/$c/flux"; [[ "${LAB_ENV:?}" == e2e ]] && dir+=/e2e
  kubectl kustomize --load-restrictor LoadRestrictionsNone "$dir" |
    kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-flux -f - >/dev/null
  rev="$(flux_expected_rev)"
  if out="$(flux_wait "$(flux_name "$c")" "$secs" "$rev")"; then echo "flux: $(flux_name "$c") Ready at $out"
  else echo "flux: $(flux_name "$c") not Ready at ${rev:-?} in ${secs}s: $out" >&2; return 1; fi
}

# smoke.sh of a Flux-managed component <c> (#138 AC6, with AC1-AC4 and AC7 on the live objects):
# prints ok/FAIL lines, returns 1 if any failed.
flux_ready() {
  local c="${1%/}" name rev out
  name="$(flux_name "$c")"
  rev="$(flux_expected_rev)"
  if [[ -z "$rev" ]]; then echo "FAIL #138 AC6 $c: no revision to check (lab source not ready)"; return 1; fi
  if ! out="$(flux_wait "$name" "${FLUX_READY_TIMEOUT:-300}" "$rev")"; then
    echo "FAIL #138 AC6 Kustomization $name is Ready at $rev: $out"; return 1
  fi
  echo "ok #138 AC6 Kustomization $name is Ready at $out"
  python3 "$FLUX_LIB/flux_ready.py" "$c" "$name"
}

LAB_ROOT_FLUX="$(cd "$FLUX_LIB/../.." && pwd)"
