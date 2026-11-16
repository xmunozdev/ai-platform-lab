#!/usr/bin/env bash
# Runs ON THE VM as the deploy user, from an unpacked release (ADR 0008):
#   <LAB_HOME>/releases/<sha>/deploy/deploy.sh <sha>
# Installs every component in dependency order with its own install.sh (LAB_ENV=vm), except those
# Flux applies (scripts/lib/components.sh flux_managed, #136; and platform/flux once Flux applies
# itself, #141: then nothing is installed), runs every smoke.sh, then points <LAB_HOME>/current
# at this release. On any failure it re-runs the previous release's deploy.sh (Helm releases also
# roll back on their own with --atomic) and exits 1.
# Plain manifests removed or renamed in the failed release are not pruned by the rollback.
#
# Env (tests override these): LAB_HOME, KUBECONFIG, KUBE_CONTEXT, LAB_ENV, DEPLOY_COMPONENTS.
set -euo pipefail

SHA="${1:?usage: deploy.sh <sha>}"
REL="$(cd "$(dirname "$0")/.." && pwd)"
LAB_HOME="${LAB_HOME:-/srv/ai-platform-lab}"
export KUBECONFIG="${KUBECONFIG:-$LAB_HOME/.kube/deployer}"
export KUBE_CONTEXT="${KUBE_CONTEXT:-lab}"
export LAB_ENV="${LAB_ENV:-vm}"
export PATH="$LAB_HOME/bin:$PATH"
# Flux-managed smokes (#138, scripts/lib/flux.sh) check Flux is Ready at main@sha1:$LAB_REVISION.
# A rollback re-runs an older release while Flux stays on main: they check lab's revision then.
if [[ -z "${DEPLOY_IS_ROLLBACK:-}" ]]; then export LAB_REVISION="$SHA"; else unset LAB_REVISION LAB_FLUX_REV; fi
cd "$REL"

t0=$SECONDS
log() { printf '[deploy %s %3ss] %s\n' "${SHA:0:7}" "$((SECONDS - t0))" "$*"; }

# Pinned kubectl + helm for the deploy user (no-op when already installed).
INSTALL_ONLY="kubectl helm" BIN_DIR="$LAB_HOME/bin" scripts/install-tools.sh >/dev/null

# shellcheck source=scripts/lib/components.sh
source scripts/lib/components.sh
# shellcheck source=scripts/lib/flux.sh
source scripts/lib/flux.sh
if [[ -n "${DEPLOY_COMPONENTS:-}" ]]; then
  read -ra wanted <<<"$DEPLOY_COMPONENTS"
else
  mapfile -t wanted < <(list_components | grep -v '^scripts/tests/')
fi
order=()
((${#wanted[@]})) && mapfile -t order < <(flux_order "${wanted[@]}")

if ! version_json="$(kubectl --context "$KUBE_CONTEXT" version -o json 2>&1)"; then
  log "cannot reach the cluster (context $KUBE_CONTEXT): $(tail -1 <<<"$version_json")"
  exit 1
fi
want_k3s="$(sed -n 's/^K3S_IMAGE="rancher\/k3s:\(v[^"]*\)".*/\1/p' scripts/e2e.sh | tr - +)"
have_k3s="$(sed -n 's/.*"gitVersion": *"\(v[^"]*\)".*/\1/p' <<<"$version_json" | tail -1)"
[[ "$have_k3s" == "$want_k3s" ]] || log "WARNING: cluster runs k3s ${have_k3s:-unknown}, repo pins $want_k3s"

# #139 AC5 (#51): Flux applies agentgateway's loopback NodePort whatever the node's kube-proxy args.
# Stop before installing anything (Flux included, on a rebuilt VM) unless every node binds
# NodePorts to 127.0.0.1: nothing has changed yet, so no rollback. Smoke re-checks it after.
if printf '%s\n' "${order[@]}" | grep -qx platform/agentgateway; then
  out="$(platform/agentgateway/check-nodeports.sh 2>&1)" || { log "$out"; exit 1; }
fi

rollback() {
  local prev
  prev="$(readlink -f "$LAB_HOME/current" 2>/dev/null || true)"
  if [[ -n "${DEPLOY_IS_ROLLBACK:-}" ]]; then log "rollback deploy failed too: manual check needed"; exit 1; fi
  if [[ -z "$prev" || "$prev" == "$REL" || ! -x "$prev/deploy/deploy.sh" ]]; then
    log "no previous release to roll back to"; exit 1
  fi
  log "ROLLING BACK to $(basename "$prev")"
  if DEPLOY_IS_ROLLBACK=1 "$prev/deploy/deploy.sh" "$(basename "$prev")"; then
    log "rolled back to $(basename "$prev"); $SHA is NOT deployed"
  else
    log "rollback FAILED; cluster may be partially on $SHA"
  fi
  exit 1
}

# Flux applies itself from main once Kustomization flux-system is Ready (#137: platform/flux/manifests
# and clusters/vm); platform/flux/install.sh is then only the bootstrap of a new or broken VM.
flux_self_managed() {
  [[ "$(kubectl --context "$KUBE_CONTEXT" -n flux-system get kustomization flux-system \
    -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null)" == True ]]
}

log "components: ${order[*]:-(none yet)}"
self_managed=0
flux_installed && flux_self_managed && self_managed=1
for c in "${order[@]}"; do
  # Flux applies these from main (clusters/vm/components, #136); their smoke still runs below.
  # Not before Flux exists (a rebuilt VM): infra/k3s then installs the old way, so platform/flux
  # (next in flux_order) finds flux-system; the rest waits for Flux and the new deploy key.
  # With every component Flux-managed (#141 AC6) a deploy applies nothing: it only smokes.
  if flux_managed "$c" && flux_installed; then
    log "skip install $c (Flux applies it)"; continue
  fi
  if [[ "$c" == platform/flux ]] && ((self_managed)); then
    log "skip install $c (Flux applies itself)"; continue
  fi
  log "install $c"
  "./$c/install.sh" || { log "install FAILED: $c"; rollback; }
done
# The revision Flux-managed smokes check, resolved once (waits up to 2 min for lab to reach $SHA).
if flux_installed; then
  LAB_FLUX_REV="$(flux_expected_rev)"
  if [[ -n "$LAB_FLUX_REV" ]]; then export LAB_FLUX_REV; log "Flux revision: $LAB_FLUX_REV"; else log "Flux: lab has no revision yet"; fi
fi
failed=0
# Flux's own objects (controllers, sync) come from main too: wait until flux-system applied this
# revision, then until the controllers it changed have rolled out (read-only; install.sh waited for
# them). Only then do the smokes' reconcile requests reach controllers with this commit's flags
# (e.g. a new --override-manager), and a controller that never gets Ready fails the deploy.
if ((self_managed)) && [[ -n "${LAB_FLUX_REV:-}" ]]; then
  if out="$(flux_wait flux-system 300 "$LAB_FLUX_REV")"; then log "Flux: flux-system Ready at $out"
  else log "Flux: flux-system not Ready at $LAB_FLUX_REV: $out"; failed=1; fi
  for d in source-controller kustomize-controller helm-controller; do
    ((failed == 0)) || break
    out="$(kubectl --context "$KUBE_CONTEXT" -n flux-system rollout status "deployment/$d" --timeout=180s 2>&1)" ||
      { log "Flux: $d not rolled out: $(tail -1 <<<"$out")"; failed=1; }
  done
fi
# The VM verify agent (deploy/verify.sh, #142) runs the same smokes; never both at once.
SMOKE_LOCK="${SMOKE_LOCK:-/var/lib/ai-platform-lab-smoke.lock}"
if [[ -r "$SMOKE_LOCK" ]]; then
  exec 8<"$SMOKE_LOCK"
  flock -w 900 8 || log "WARNING: the verify agent still holds $SMOKE_LOCK after 15 min; smoking anyway"
fi
for c in "${order[@]}"; do
  log "smoke $c"
  "./$c/smoke.sh" || failed=1
done
((failed == 0)) || { log "smoke checks FAILED"; rollback; }

if [[ -z "${DEPLOY_IS_ROLLBACK:-}" ]]; then
  ln -sfn "$REL" "$LAB_HOME/current"
  # Keep the 5 newest releases, never the current one.
  find "$LAB_HOME/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -rn |
    tail -n +6 | cut -d' ' -f2- | { grep -vxF "$REL" || true; } | xargs -r rm -rf
fi
log "deployed $SHA"
