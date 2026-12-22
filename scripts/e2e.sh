#!/usr/bin/env bash
# Throwaway k3s in Docker (ADR 0009): create the cluster, install the components and their deps
# with the same install.sh the VM uses, prove idempotency (--full and named components), smoke-test
# the targets, tear down. Their images are pulled in parallel in the background while installs run;
# a component installs as soon as its deps have (several at once: install_all, scripts/lib/components.sh).
#   scripts/e2e.sh <component> [...]   smoke these; their deps are installed, not smoked
#   scripts/e2e.sh --changed <base>    smoke components changed since <base>; their dependents are
#                                      installed but not smoked, and nothing is installed twice
#                                      A diff of only our images' digest pins (pin_only) passes at once.
#   scripts/e2e.sh --all               core tier (nightly): install every component once and smoke
#                                      it without the full-tier checks (`s.full`, scripts/lib/smoke.py)
#   scripts/e2e.sh --full              full tier (weekly, on demand): --all with every smoke check
#                                      (SMOKE_FULL=1), each component installed twice
#   scripts/e2e.sh --takeover <ref> <component> [...]   install <ref>'s version the old way first,
#                                      then this tree through Flux: same objects, no duplicates;
#                                      a target's e2e/takeover.sh before|after <dir> adds its own
#                                      data check around the switch
#   scripts/e2e.sh --reuse <component> [...]   local inner loop: on the cluster a previous
#                                      E2E_KEEP=1 run kept, re-push the tree (Flux-managed), reinstall
#                                      only these, smoke only these. No deps, never in CI.
# Env: E2E_KEEP=1 keeps the cluster (context k3d-lab-e2e) for debugging.
#      E2E_JOBS (default 4): installs at once.
#      SMOKE_FULL=1 runs the full-tier smoke checks without --full.
#      E2E_NO_SMOKE=1 installs as usual but runs no smoke.py (PR CI, unless the PR changes an
#      authorization path); --all and --full ignore it.
#      E2E_SHARD=<i>/<n> with --all or --full: installs every component, smokes the i-th of n parts.
#      E2E_REGISTRY_PORT (default 5055): host port of the registry for platform/delivery/flux.
#      E2E_DRY_RUN=1 prints the installs and smoke decisions, no cluster.
# Smoke output: each component prints only its FAIL and SKIP lines (all non-ok lines if it
# failed) and one summary line.
#      E2E_FORCE_FAIL=1 fails before the cluster (tests the nightly failure path).
#      E2E_PULL_BACKOFF (default 15): seconds, times the attempt, before retrying a k3d create after a transient registry error.
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck source=scripts/lib/components.sh
source scripts/lib/components.sh

K3S_IMAGE="rancher/k3s:v1.36.5-k3s1" # same as the VM (deploy/bootstrap-vm.sh)
CLUSTER=lab-e2e
CTX="k3d-$CLUSTER"
# platform/delivery/flux: a local registry for the OCI artifact of the working tree. Inside the
# cluster it is k3d-lab-e2e-registry:5000 (platform/delivery/flux/e2e/source.yaml).
REGISTRY_IMAGE="registry:3.0.0"
REGISTRY=k3d-lab-e2e-registry
export E2E_REGISTRY="127.0.0.1:${E2E_REGISTRY_PORT:-5055}"
t0=$SECONDS
log() { printf '[e2e %3ss] %s\n' "$((SECONDS - t0))" "$*"; }

mode=targets
full=0
takeover=""
reuse=0
if [[ "${1:-}" == --takeover ]]; then takeover="${2:?--takeover needs a git ref}"; shift 2; fi
if [[ "${1:-}" == --reuse ]]; then
  # CI always pays for a fresh cluster; it is the gate, reuse is only for local retries.
  if [[ "${GITHUB_ACTIONS:-}" == true ]]; then echo "FAIL --reuse is for local runs only: CI runs the full e2e"; exit 2; fi
  [[ -z "$takeover" ]] || { echo "--reuse and --takeover don't combine: a takeover needs a fresh cluster"; exit 2; }
  reuse=1; shift
  [[ $# -gt 0 && "$1" != -* ]] || { echo "--reuse needs component paths"; exit 2; }
fi
case "${1:-}" in
  --changed)
    mode=changed
    if pin_only "${2:?--changed needs a base ref}"; then log "only digest pins of images e2e builds from the tree: nothing to test"; exit 0; fi
    mapfile -t direct < <(changed_direct "${2:?--changed needs a base ref}")
    mapfile -t targets < <(changed_components "$2") ;;
  --all | --full)
    mode=all
    if [[ "$1" == --full ]]; then full=1; export SMOKE_FULL=1; fi
    mapfile -t targets < <(list_components | grep -v '^scripts/tests/') ;;
  "" | -h | --help) sed -n '2,/^set -/{/^set -/!p}' "$0"; exit 2 ;;
  *) targets=("$@") ;;
esac
if ((${#targets[@]} == 0)); then log "no components to test"; exit 0; fi
targets=("${targets[@]%/}")
smoke_all() { # runs the smoke.py of each `smoke` line; logs the skipped dependencies
  local line c failed=0
  for line in "${plan[@]}"; do
    c="${line#* }"
    if [[ "$line" == skip* ]]; then log "skip smoke $c (dependency)"; continue; fi
    if [[ "$line" == shard* ]]; then log "skip smoke $c (another shard's)"; continue; fi
    if [[ "$line" == dependent* ]]; then log "skip smoke $c (dependent: deployed, not smoked on PRs; nightly --all smokes it)"; continue; fi
    if ((NO_SMOKE)); then log "skip smoke $c (E2E_NO_SMOKE=1: nightly --all smokes it)"; continue; fi
    if ((DRY)); then log "smoke $c"; else smoke_one "$c" || failed=1; fi
  done
  return "$failed"
}
smoke_one() { # <component>: prints its FAIL and SKIP lines (every non-ok line if it failed), then one summary
  local c="$1" t=$SECONDS out rc=0
  out="$("./$c/smoke.py" 2>&1)" || rc=$?
  if ((rc)); then grep -v '^ok ' <<<"$out" || true; else grep '^SKIP' <<<"$out" || true; fi
  count() { grep -c "^$1" <<<"$out" || true; }
  log "smoke $c: $(count "ok ") ok, $(count SKIP) skip, $(count FAIL) fail ($((SECONDS - t))s)$( ((rc)) && echo ' FAILED')"
  return "$rc"
}
DRY=0
[[ "${E2E_DRY_RUN:-}" == 1 ]] && DRY=1
TWICE=0 # the second install pass proves idempotency: the full tier and named components
[[ "$mode" == targets ]] || ((full)) && TWICE=1
NO_SMOKE=0
[[ "${E2E_NO_SMOKE:-}" == 1 && "$mode" != all ]] && NO_SMOKE=1
mirror_charts() { # <dir> <component>...: the charts of the Flux-managed ones into the k3d registry
  local dir="$1" c chart ver
  shift
  # Pods in a cloud sandbox can't reach quay.io and co. Their flux/e2e overlay points the chart
  # OCIRepository here.
  for c in "$@"; do
    if [[ ! -f "$c/chart.env" ]] || ! flux_managed "$c"; then continue; fi
    chart="$(sed -n 's/^CHART=//p' "$c/chart.env")" ver="$(sed -n 's/^CHART_VERSION=//p' "$c/chart.env")"
    mkdir -p "$dir"
    helm pull "$chart" --version "$ver" -d "$dir" >/dev/null 2>&1 || { log "helm pull $chart:$ver failed"; return 1; }
    NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1,localhost${no_proxy:+,$no_proxy}" \
      helm push "$dir/$(basename "$chart")-$ver.tgz" "oci://$E2E_REGISTRY/charts" --plain-http >/dev/null 2>&1 ||
      { log "helm push $chart:$ver to the registry failed"; return 1; }
    log "mirrored $chart:$ver"
  done
}
prepull() { # <component>...: pull their e2e images into the node, 4 at a time; never fails
  local node="k3d-$CLUSTER-server-0" c
  {
    for c in "$@"; do scripts/render.sh "$c" e2e 2>/dev/null || true; done |
      sed -nE "s/^[[:space:]-]*image:[[:space:]]*[\"']?([^\"' ]+).*/\1/p" |
      grep -v '^ghcr.io/xmunozdev/' # built from the tree by install.sh
    sed -nE 's/^(BUSYBOX|CURL) = "([^"]+)"/\2/p' scripts/lib/smoke.py # the smoke probes
  } | sort -u | xargs -r -P 4 -I{} docker exec "$node" crictl pull {} >/dev/null 2>&1 || true
}
dump_state() { # what a failed run leaves behind: pods, warning events, logs of unhealthy pods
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
}

if ((reuse)); then
  # The targets only, in install order; no cluster, no registry, no deps.
  mapfile -t order < <(flux_order "${targets[@]}")
  installs=()
  for c in "${order[@]}"; do [[ " ${targets[*]} " == *" $c "* ]] && installs+=("$c"); done
  plan=(); for c in "${installs[@]}"; do plan+=("smoke $c"); done
  flux=0; for c in "${installs[@]}"; do flux_managed "$c" && flux=1; done
  # Fail fast (a few seconds) when there is nothing to reuse.
  if ! k3d cluster get "$CLUSTER" >/dev/null 2>&1 ||
    ! kubectl --context "$CTX" get --raw=/readyz --request-timeout=3s >/dev/null 2>&1; then
    echo "FAIL --reuse: no kept cluster $CTX. Create it once with: E2E_KEEP=1 scripts/e2e.sh ${targets[*]}"
    exit 1
  fi
  log "reusing $CTX (no new cluster, no deps): ${installs[*]}"
  if ((DRY)); then
    ((flux)) && log "push the working tree to oci://$E2E_REGISTRY/lab:e2e"
    for c in "${installs[@]}"; do log "install $c"; done
    smoke_all; exit 0
  fi
  work="$(mktemp -d)"
  trap 'rc=$?; ((rc != 0)) && dump_state; rm -rf "$work"
    log "kept cluster $CTX (delete with: k3d cluster delete $CLUSTER)"; log "done (exit $rc)"' EXIT
  export KUBE_CONTEXT="$CTX" LAB_ENV=e2e
  if ((flux)); then
    # The tree as it is now, so flux_apply/flux_ready wait for this digest.
    kubectl --context "$CTX" get crd kustomizations.kustomize.toolkit.fluxcd.io >/dev/null 2>&1 ||
      { echo "FAIL --reuse: platform/delivery/flux is not on $CTX; run E2E_KEEP=1 scripts/e2e.sh ${targets[*]} first"; exit 1; }
    log "pushing the working tree to oci://$E2E_REGISTRY/lab:e2e"
    log "pushed $(platform/delivery/flux/e2e/push.sh)"
    kubectl --context "$CTX" -n flux-system annotate --overwrite ocirepository/lab \
      "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null
    mirror_charts "$work/charts" "${installs[@]}" || exit 1
    # A target's dependsOn waits for its deps to be Ready at the new revision too. Flux applies the
    # deps from the same source anyway; reconcile them now in dependency order (not install.sh),
    # or each link of the chain waits for Flux's 30 s dependency retry.
    # shellcheck source=scripts/lib/flux.sh
    source scripts/lib/flux.sh
    rev="$(flux_expected_rev)"
    for c in "${order[@]}"; do
      [[ " ${targets[*]} " == *" $c "* ]] && continue
      flux_managed "$c" || continue
      out="$(flux_wait "$(flux_name "$c")" 300 "$rev")" || { echo "FAIL --reuse: $(flux_name "$c") not Ready at $rev: $out"; exit 1; }
      log "dependency $(flux_name "$c") reconciled at ${out##*@}"
    done
  fi
  for c in "${installs[@]}"; do
    log "install $c"
    "./$c/install.sh"
  done
  smoke_all || { log "smoke checks failed"; exit 1; }
  log "all smoke checks passed"
  exit 0
fi

# Flux-managed components (listed in clusters/vm/components) need platform/delivery/flux, right
# after infra/k3s; infra/k3s is installed again once Flux is up, which hands it over to Flux.
mapfile -t order < <(flux_order "${targets[@]}")
installs=()
for c in "${order[@]}"; do
  installs+=("$c")
  if [[ "$c" == platform/delivery/flux && "${order[0]}" == infra/k3s ]] && flux_managed infra/k3s; then installs+=(infra/k3s); fi
done
mapfile -t plan < <(smoke_plan "$mode" "${targets[@]}")
if [[ -n "${E2E_SHARD:-}" ]]; then
  if ! [[ "$mode" == all && "$E2E_SHARD" =~ ^([1-9])/([1-9])$ ]] || ((BASH_REMATCH[1] > BASH_REMATCH[2])); then
    echo "E2E_SHARD=$E2E_SHARD: use <i>/<n>, i <= n, with --all or --full"; exit 2
  fi
  mine="$(smoke_shard "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "${plan[@]#* }")"
  for i in "${!plan[@]}"; do [[ $'\n'"$mine"$'\n' == *$'\n'"${plan[$i]#* }"$'\n'* ]] || plan[i]="shard ${plan[$i]#* }"; done
fi
if [[ "$mode" == changed ]]; then # smoke what the diff touched; dependents only prove they install
  for i in "${!plan[@]}"; do
    c="${plan[$i]#* }"
    [[ "${plan[$i]}" == smoke* && " ${direct[*]} " != *" $c "* ]] && plan[i]="dependent $c"
  done
fi
log "components (install order): ${installs[*]}"

if [[ "${E2E_FORCE_FAIL:-}" == 1 ]]; then echo "FAIL forced (E2E_FORCE_FAIL=1)"; exit 1; fi
if ((DRY)); then
  for c in "${installs[@]}"; do log "install $c"; done
  ((TWICE)) && for c in "${order[@]}"; do log "install $c again"; done
  smoke_all
  exit 0
fi

# --- cluster, with workarounds only where the host needs them (ADR 0009) ---
work="$(mktemp -d)"
args=(cluster create "$CLUSTER" --image "$K3S_IMAGE" --no-lb --wait --timeout 180s
  --k3s-arg "--disable=traefik@server:0"
  # NodePorts on loopback only, as deploy/k3s-config.sh sets on the VM (ADR 0012).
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
for c in "${order[@]}"; do [[ "$c" == platform/delivery/flux ]] && flux=1; done

prepull_pid=""
cleanup() {
  local rc=$?
  [[ -n "$prepull_pid" ]] && { kill "$prepull_pid" 2>/dev/null || true; }
  ((rc != 0)) && dump_state
  if [[ "${E2E_KEEP:-}" == 1 ]]; then
    log "kept cluster: kubectl --context $CTX ... ; delete with: k3d cluster delete $CLUSTER"
  else
    k3d cluster delete "$CLUSTER" >/dev/null 2>&1 || true
    ((flux)) && { k3d registry delete "$REGISTRY" >/dev/null 2>&1 || true; }
  fi
  if [[ -n "$takeover" ]]; then git worktree remove --force "$work/old" >/dev/null 2>&1 || true; fi
  rm -rf "$work"
  log "done (exit $rc)"
}
trap cleanup EXIT

# Registries (GHCR, Docker Hub) answer 5xx or time out now and then: retry a create that hit one,
# after deleting whatever it left. Other errors (a wrong tag, a bad flag) fail at once.
k3d_create() { # <log> <cluster|registry> create <name> [args...]
  local out="$1" i; shift
  for i in 1 2 3; do
    k3d "$@" >"$out" 2>&1 && return 0
    if ((i == 3)) || ! grep -qE 'Service Unavailable|Bad Gateway|Gateway Timeout|TLS handshake timeout|i/o timeout|connection reset' "$out"; then
      cat "$out"; return 1
    fi
    log "k3d $1 create: transient registry/network error (attempt $i/3), retrying"
    k3d "$1" delete "$3" >/dev/null 2>&1 || true
    sleep $((i * ${E2E_PULL_BACKOFF:-15}))
  done
}

k3d cluster delete "$CLUSTER" >/dev/null 2>&1 || true
if ((flux)); then
  k3d registry delete "$REGISTRY" >/dev/null 2>&1 || true
  log "creating registry $REGISTRY ($REGISTRY_IMAGE) on $E2E_REGISTRY"
  k3d_create "$work/reg.log" registry create "${REGISTRY#k3d-}" --image "$REGISTRY_IMAGE" --port "$E2E_REGISTRY" || exit 1
  args+=(--registry-use "$REGISTRY:${E2E_REGISTRY##*:}")
fi
log "creating k3s cluster ($K3S_IMAGE)"
k3d_create "$work/k3d.log" "${args[@]}" || exit 1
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
prepull "${order[@]}" &
prepull_pid=$!
if ((flux)); then
  log "pushing the working tree to oci://$E2E_REGISTRY/lab:e2e"
  log "pushed $(platform/delivery/flux/e2e/push.sh)"
  # The charts of Flux-managed components, mirrored into the registry.
  mirror_charts "$work/charts" "${order[@]}" || exit 1
fi

export KUBE_CONTEXT="$CTX" LAB_ENV=e2e
# --takeover: <ref>'s install.sh first, as the VM ran them before Flux.
snapshot() { # kind namespace name uid of the objects a takeover must keep
  kubectl --context "$CTX" get namespaces,crd,deployments,networkpolicies,resourcequotas,persistentvolumeclaims -A --no-headers \
    -o custom-columns=K:.kind,NS:.metadata.namespace,N:.metadata.name,U:.metadata.uid | sort
}
if [[ -n "$takeover" ]]; then
  git worktree add --detach "$work/old" "$takeover" >/dev/null 2>&1 || { log "git worktree $takeover failed"; exit 1; }
  # <ref>'s own order: flux_order once it has one, so its Flux-managed deps find Flux, and
  # infra/k3s again right after Flux (where <ref> has it) when <ref> has it on Flux (as `installs` above).
  # shellcheck disable=SC2016 # expanded by the inner bash
  mapfile -t old < <(cd "$work/old" && bash -c 'source scripts/lib/components.sh
    if ! declare -F flux_order >/dev/null; then resolve_order "$@"; exit; fi
    mapfile -t o < <(flux_order "$@")
    for c in "${o[@]}"; do
      echo "$c"
      [[ "$c" == platform/*flux && "${o[0]}" == infra/k3s ]] && flux_managed infra/k3s && echo infra/k3s
    done' _ "${targets[@]}")
  ((${#old[@]})) || { log "nothing to install from $takeover: it must have the components at the same paths"; exit 1; }
  for c in "${old[@]}"; do
    log "install $c from $takeover (the old way)"
    "$work/old/$c/install.sh"
  done
  snapshot >"$work/before"
  # Data a target must keep across the switch: written now, checked after the Flux installs.
  for c in "${targets[@]}"; do
    [[ -x "$c/e2e/takeover.sh" ]] || continue
    log "takeover: $c data before"; "./$c/e2e/takeover.sh" before "$work"
  done
fi
install_all "$work" "${installs[@]}" || exit 1
if ((TWICE)); then
  for c in "${order[@]}"; do
    log "install $c again (must be idempotent)"
    "./$c/install.sh" >/dev/null
  done
fi

if [[ -n "$takeover" ]]; then
  for c in "${targets[@]}"; do
    [[ -x "$c/e2e/takeover.sh" ]] || continue
    "./$c/e2e/takeover.sh" after "$work" || { log "takeover: $c lost data"; exit 1; }
  done
fi
smoke_all || { log "smoke checks failed"; exit 1; }
if [[ -n "$takeover" ]]; then
  # Same objects (UIDs) as before the takeover, and each Helm release upgraded in place.
  gone="$(comm -23 "$work/before" <(snapshot))"
  if [[ -n "$gone" ]]; then echo "FAIL objects replaced or deleted by the takeover:"; echo "$gone"; exit 1; fi
  echo "ok takeover from $takeover: all $(wc -l <"$work/before") namespaces, CRDs, Deployments, policies, quotas, PVCs kept (same UIDs)"
  for c in "${targets[@]}"; do
    [[ -f "$c/chart.env" ]] || continue
    rel="$(sed -n 's/^RELEASE=//p' "$c/chart.env")" ns="$(sed -n 's/^NAMESPACE=//p' "$c/chart.env")"
    h="$(helm --kube-context "$CTX" -n "$ns" history "$rel" -o json | python3 -c 'import json,sys
h=json.load(sys.stdin); print(len(h), h[0]["description"], "->", h[-1]["status"], h[-1]["description"])')"
    if [[ "$h" =~ ^([2-9]|[1-9][0-9]+)\ Install\ complete\ -\>\ deployed\ Upgrade ]]; then
      echo "ok Helm release $ns/$rel adopted by helm-controller: $h"
    else echo "FAIL Helm release $ns/$rel adopted (upgraded in place): history $h"; exit 1; fi
  done
fi
if ((NO_SMOKE)); then log "deployed; smoke skipped (E2E_NO_SMOKE=1)"; else log "all smoke checks passed"; fi
