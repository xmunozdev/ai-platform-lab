#!/usr/bin/env bash
# Throwaway k3s in Docker (ADR 0009): create the cluster, install the components and their deps
# with the same install.sh the VM uses, prove idempotency, smoke-test the targets, tear down.
#   scripts/e2e.sh <component> [...]   smoke these; their deps are installed, not smoked
#   scripts/e2e.sh --changed <base>    smoke components changed since <base> plus their dependents
#   scripts/e2e.sh --all               install and smoke every component (nightly, #94)
# Env: E2E_KEEP=1 keeps the cluster (context k3d-lab-e2e) for debugging.
#      E2E_REGISTRY_PORT (default 5055): host port of the registry for platform/flux (#136).
#      E2E_DRY_RUN=1 prints the installs and smoke decisions, no cluster.
#      E2E_FORCE_FAIL=1 fails before the cluster (tests the nightly failure path).
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck source=scripts/lib/components.sh
source scripts/lib/components.sh

K3S_IMAGE="rancher/k3s:v1.36.5-k3s1" # same as the VM (docs/architecture.md §9)
CLUSTER=lab-e2e
CTX="k3d-$CLUSTER"
# platform/flux (#136): a local registry for the OCI artifact of the working tree. Inside the
# cluster it is k3d-lab-e2e-registry:5000 (platform/flux/e2e/source.yaml).
REGISTRY_IMAGE="registry:3.0.0"
REGISTRY=k3d-lab-e2e-registry
export E2E_REGISTRY="127.0.0.1:${E2E_REGISTRY_PORT:-5055}"
t0=$SECONDS
log() { printf '[e2e %3ss] %s\n' "$((SECONDS - t0))" "$*"; }

mode=targets
case "${1:-}" in
  --changed) mapfile -t targets < <(changed_components "${2:?--changed needs a base ref}") ;;
  --all) mode=all; mapfile -t targets < <(list_components | grep -v '^scripts/tests/') ;;
  "" | -h | --help) sed -n '2,10p' "$0"; exit 2 ;;
  *) targets=("$@") ;;
esac
if ((${#targets[@]} == 0)); then log "no components to test"; exit 0; fi
mapfile -t order < <(resolve_order "${targets[@]}")
mapfile -t plan < <(smoke_plan "$mode" "${targets[@]}")
log "components (install order): ${order[*]}"

if [[ "${E2E_FORCE_FAIL:-}" == 1 ]]; then echo "FAIL forced (E2E_FORCE_FAIL=1)"; exit 1; fi
smoke_all() { # runs the smoke.sh of each `smoke` line; logs the skipped dependencies
  local line c failed=0
  for line in "${plan[@]}"; do
    c="${line#* }"
    if [[ "$line" == skip* ]]; then log "skip smoke $c (dependency)"; continue; fi
    log "smoke $c"
    ((DRY)) || "./$c/smoke.sh" || failed=1
  done
  return "$failed"
}
DRY=0
if [[ "${E2E_DRY_RUN:-}" == 1 ]]; then
  DRY=1
  for c in "${order[@]}"; do log "install $c"; done
  for c in "${order[@]}"; do log "install $c again"; done
  smoke_all
  exit 0
fi

# --- cluster, with workarounds only where the host needs them (ADR 0009) ---
work="$(mktemp -d)"
args=(cluster create "$CLUSTER" --image "$K3S_IMAGE" --no-lb --wait --timeout 180s
  --k3s-arg "--disable=traefik@server:0"
  # NodePorts on loopback only, as deploy/k3s-config.sh sets on the VM (#51, ADR 0012).
  --k3s-arg "--kube-proxy-arg=nodeport-addresses=127.0.0.1/32@server:0")
if [[ "$(stat -fc %T /sys/fs/cgroup)" != cgroup2fs ]]; then
  log "cgroup v1 host: kubelet fail-cgroupv1=false"
  args+=(--k3s-arg "--kubelet-arg=fail-cgroupv1=false@server:0")
fi
ca="${E2E_CA_BUNDLE:-/root/.ccr/ca-bundle.crt}"
if [[ -f "$ca" ]]; then
  log "egress proxy CA found: mounting it into the node"
  args+=(-v "$ca:/etc/ssl/certs/ca-certificates.crt@server:0")
fi
# Only a root that still can't lower it is a restricted sandbox; non-root CI runners just lack the right.
if [[ $(id -u) == 0 ]] && ! (echo -1 >/proc/self/oom_score_adj) 2>/dev/null; then
  log "host can't lower oom_score_adj: containerd restrict_oom_score_adj"
  printf "[plugins.'io.containerd.cri.v1.runtime']\n  restrict_oom_score_adj = true\n" >"$work/oom.toml"
  args+=(-v "$work/oom.toml:/var/lib/rancher/k3s/agent/etc/containerd/config-v3.toml.d/oom.toml@server:0")
fi

flux=0
for c in "${order[@]}"; do [[ "$c" == platform/flux ]] && flux=1; done

cleanup() {
  local rc=$?
  if ((rc != 0)); then
    echo; log "FAILED - cluster state:"
    kubectl --context "$CTX" get pods -A -o wide 2>/dev/null || true
    echo "--- recent warning events"
    kubectl --context "$CTX" get events -A --field-selector type=Warning \
      --sort-by=.lastTimestamp 2>/dev/null | tail -25 || true
    kubectl --context "$CTX" get pods -A --no-headers 2>/dev/null |
      awk '$4 != "Running" && $4 != "Completed" {print $1, $2}' | head -5 |
      while read -r ns pod; do
        echo "--- logs $ns/$pod"
        kubectl --context "$CTX" -n "$ns" logs "$pod" --all-containers --tail=40 2>&1 || true
      done
  fi
  if [[ "${E2E_KEEP:-}" == 1 ]]; then
    log "kept cluster: kubectl --context $CTX ... ; delete with: k3d cluster delete $CLUSTER"
  else
    k3d cluster delete "$CLUSTER" >/dev/null 2>&1 || true
    ((flux)) && { k3d registry delete "$REGISTRY" >/dev/null 2>&1 || true; }
  fi
  rm -rf "$work"
  log "done (exit $rc)"
}
trap cleanup EXIT

k3d cluster delete "$CLUSTER" >/dev/null 2>&1 || true
if ((flux)); then
  k3d registry delete "$REGISTRY" >/dev/null 2>&1 || true
  log "creating registry $REGISTRY ($REGISTRY_IMAGE) on $E2E_REGISTRY"
  k3d registry create "${REGISTRY#k3d-}" --image "$REGISTRY_IMAGE" --port "$E2E_REGISTRY" >"$work/reg.log" 2>&1 ||
    { cat "$work/reg.log"; exit 1; }
  args+=(--registry-use "$REGISTRY:${E2E_REGISTRY##*:}")
fi
log "creating k3s cluster ($K3S_IMAGE)"
k3d "${args[@]}" >"$work/k3d.log" 2>&1 || { cat "$work/k3d.log"; exit 1; }
k3d kubeconfig merge "$CLUSTER" --kubeconfig-merge-default >/dev/null
kubectl --context "$CTX" wait --for=condition=Ready node --all --timeout=120s >/dev/null
# k3s creates its add-ons (CoreDNS, …) a few seconds after the node is Ready.
for _ in $(seq 1 60); do kubectl --context "$CTX" -n kube-system get deployment coredns >/dev/null 2>&1 && break; sleep 2; done
# Not `wait --for=condition=Available`: CoreDNS has 1 replica with maxUnavailable 1, so it counts
# as Available with zero pods. rollout status waits until every replica is really available.
for d in $(kubectl --context "$CTX" -n kube-system get deployment -o name); do
  kubectl --context "$CTX" -n kube-system rollout status "$d" --timeout=180s >/dev/null
done
log "cluster ready"
if ((flux)); then
  log "pushing the working tree to oci://$E2E_REGISTRY/lab:e2e"
  log "pushed $(platform/flux/e2e/push.sh)"
fi

export KUBE_CONTEXT="$CTX" LAB_ENV=e2e
for c in "${order[@]}"; do
  log "install $c"
  "./$c/install.sh"
done
for c in "${order[@]}"; do
  log "install $c again (must be idempotent)"
  "./$c/install.sh" >/dev/null
done

smoke_all || { log "smoke checks failed"; exit 1; }
log "all smoke checks passed"
