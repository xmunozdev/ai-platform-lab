# shellcheck shell=bash
# Flux-managed components (ADR 0021; k8s-component skill, "Flux"). Sourced by their
# install.sh (flux_apply) and smoke.py (flux_ready). Needs KUBE_CONTEXT and LAB_ENV.
#   e2e: the Flux objects come from <c>/flux/e2e and read OCIRepository `lab` (the pushed tree).
#   vm:  lab-root applies <c>/flux from GitRepository `lab` (main); install.sh doesn't run there.

FLUX_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_fk() { kubectl --context "$KUBE_CONTEXT" -n flux-system "$@"; }

# Flux object name of a component: infra/k3s -> infra-k3s, else its folder's name in any slice
# (platform/cert-manager, platform/edge/cert-manager -> cert-manager).
flux_name() { local c="${1%/}"; [[ "$c" == infra/* ]] && echo "${c//\//-}" || echo "${c##*/}"; }

# True when the Flux CRDs are on the cluster (platform/flux is installed).
flux_installed() { kubectl --context "$KUBE_CONTEXT" get crd kustomizations.kustomize.toolkit.fluxcd.io >/dev/null 2>&1; }

# The revision every Flux object of the lab must reach, as a substring of its revision:
#   e2e: @<digest> the k3d registry serves for lab:e2e now (scripts/e2e.sh pushed it);
#   vm:  main@sha1:$LAB_REVISION (when the caller exports a commit). If GitRepository lab
#        doesn't reach it in 2 min (main moved on, or a rollback), lab's current revision.
flux_expected_rev() {
  if [[ -n "${LAB_FLUX_REV:-}" ]]; then echo "$LAB_FLUX_REV"; return 0; fi # the caller resolved it once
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
# Re-requests every 15 s (same token), and nudges lab-root, which creates <name> on the VM. Stops
# early when Flux gave up on that reconcile (flux_gave_up), for flux_apply, flux_ready and --reuse.
flux_wait() {
  local name="$1" secs="$2" rev="$3" i got token ready reason gens handled applied attempted
  token="$(date +%s%N)"
  for i in $(seq 1 "$secs"); do
    ((i % 15 == 1)) && _fk annotate --overwrite "kustomization/$name" "reconcile.fluxcd.io/requestedAt=$token" >/dev/null 2>&1
    ((i % 15 == 1 && i > 1)) && _fk annotate --overwrite kustomization/lab-root "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1
    got="$(_fk get kustomization "$name" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}|{.status.conditions[?(@.type=="Ready")].reason}|{.metadata.generation}/{.status.observedGeneration}|{.status.lastHandledReconcileAt}|{.status.lastAppliedRevision}|{.status.lastAttemptedRevision}' 2>/dev/null)"
    IFS='|' read -r ready reason gens handled applied attempted <<<"$got"
    if [[ "$ready" == True && "${gens%/*}" == "${gens#*/}" && "$handled" == "$token" && -n "$rev" && "$applied" == *"$rev"* ]]; then
      echo "$applied"; return 0
    fi
    if flux_gave_up "$ready" "$reason" "$handled" "$attempted" "$token" "$rev"; then
      echo "Flux gave up after ${i}s ($reason): $(_fk get kustomization "$name" -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}' 2>&1)"
      return 1
    fi
    sleep 1
  done
  echo "${got:-not found}: $(_fk get kustomization "$name" -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}' 2>&1)"
  return 1
}

# True when Flux gave up on the reconcile requested here (<token>, set after the apply, so that
# attempt read the current spec) at a revision containing <rev>: Ready=False because the build
# failed or the health check failed (timed out at the Kustomization's own `timeout`, or a `failed`
# expression matched). Flux retries only after retryInterval (unset: = interval, 10m), past any
# wait here; a short retryInterval would make this stop cut off that retry. Other False reasons (an
# apply error, a dependency not Ready) may still pass soon, so the wait goes on. No generation
# check: a failed first attempt leaves status.observedGeneration unset.
#   flux_gave_up <ready> <reason> <handled-at> <attempted-rev> <token> <rev>
flux_gave_up() {
  local ready="$1" reason="$2" handled="$3" attempted="$4" token="$5" rev="$6"
  [[ "$ready" == False && "$reason" =~ ^(HealthCheckFailed|BuildFailed)$ && "$handled" == "$token" &&
    -n "$rev" && "$attempted" == *"$rev"* ]]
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

# smoke.py of a Flux-managed component <c> (Smoke.flux_ready), on the live objects:
# prints ok/FAIL lines, returns 1 if any failed.
flux_ready() {
  local c="${1%/}" name rev out
  name="$(flux_name "$c")"
  rev="$(flux_expected_rev)"
  if [[ -z "$rev" ]]; then echo "FAIL $c: no revision to check (lab source not ready)"; return 1; fi
  if ! out="$(flux_wait "$name" "${FLUX_READY_TIMEOUT:-300}" "$rev")"; then
    echo "FAIL Kustomization $name is Ready at $rev: $out"; return 1
  fi
  echo "ok Kustomization $name is Ready at $out"
  python3 "$FLUX_LIB/flux_ready.py" "$c" "$name"
}

LAB_ROOT_FLUX="$(cd "$FLUX_LIB/../.." && pwd)"

# k3d_image <component> <image>: builds app/Dockerfile (context: the repo root) as <image> and
# imports it into the e2e k3d cluster. One build + import at a time: in parallel, another build
# on the same Docker daemon truncates the shared base layer mid-import. A failed import would
# otherwise surface only as ImagePullBackOff after Flux's timeout: check the image is on the node
# and say why if not.
k3d_image() {
  local name="$1" image="$2" cluster="${KUBE_CONTEXT#k3d-}" out="" lock i ok=""
  local node="k3d-$cluster-server-0"
  exec {lock}>"${TMPDIR:-/tmp}/lab-k3d-image-$cluster.lock"
  flock "$lock"
  docker build -q -f app/Dockerfile -t "$image" "$LAB_ROOT_FLUX" >/dev/null
  # k3d reports success even when its ctr import failed (seen: its tarball, named by the second,
  # gone before ctr read it), so check the node and import again. crictl's 2 s default timeout
  # expires under parallel installs.
  for i in 1 2 3; do
    out="$(k3d image import -c "$cluster" "$image" 2>&1)" || true
    if docker exec "$node" crictl --timeout 30s inspecti "$image" >/dev/null 2>&1; then ok=1; break; fi
    sleep 3
  done
  flock -u "$lock"; exec {lock}>&-
  [[ -n "$ok" ]] && return 0
  echo "$name: $image is not on $node after $i k3d image imports; the last said:" >&2
  tail -n 6 <<<"$out" >&2
  docker exec "$node" df -h /var/lib/rancher 2>&1 | tail -n 1 >&2
  return 1
}
