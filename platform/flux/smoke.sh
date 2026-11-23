#!/usr/bin/env bash
# Flux (ADR 0021): only Flux reaches source-controller; in e2e it applies and prunes from the pushed
# artifact (scripts/e2e.sh pushes the tree); on the VM GitRepository `lab` pulls main, and SKIPs
# until the owner adds the deploy key; manual changes are reverted. Probes carry smoke=flux.
set -uo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
N=flux-system
IMAGE=busybox:1.37
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=flux --ignore-not-found --timeout=60s >/dev/null 2>&1
  # Left by an older run (before the outside probe needed a temporary egress policy).
  k -n agents delete networkpolicy smoke-flux-egress --ignore-not-found >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# A pod in another namespace can't reach source-controller's artifact server; a pod with the
# kustomize-controller labels can (control). Long-lived probes, programmed for $SETTLE s first.
# The outside probe runs in lab-smoke, which has no NetworkPolicy (its egress is open), so what
# blocks it is flux-system's ingress rule (no temporary NetworkPolicy: lab-smoke can't make one).
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
probe() { # namespace name labels
  k -n "$1" run "$2" --image="$IMAGE" --restart=Never --labels="smoke=flux${3:+,$3}" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$IMAGE"'","command":["sleep","300"],'"$spec"'}]}}' >/dev/null 2>&1
}
probe "$N" smoke-flux-kc "app=kustomize-controller"
probe "$SMOKE_NODE_NS" smoke-flux-outside ""
k -n "$N" wait pod/smoke-flux-kc --for=condition=Ready --timeout=120s >/dev/null 2>&1
k -n "$SMOKE_NODE_NS" wait pod/smoke-flux-outside --for=condition=Ready --timeout=120s >/dev/null 2>&1
sleep "$SETTLE"
# The TCP connect to the Service decides (an HTTP error status would still mean "reachable");
# fetch() only adds wget's error to a failure message.
fetch() { k -n "$1" exec "$2" -- sh -c 'wget -q -T 5 -O /dev/null http://source-controller.flux-system.svc.cluster.local./ 2>&1; echo "rc=$?"' 2>&1 | tail -1; }
reach() { k -n "$1" exec "$2" -- sh -c 'nc -z -w 5 source-controller.flux-system.svc.cluster.local. 80 && echo OPEN || echo CLOSED' 2>&1 | tail -1; }
if [[ "$(reach "$N" smoke-flux-kc)" != OPEN ]]; then
  bad "a pod with the kustomize-controller labels reaches source-controller (control): $(fetch "$N" smoke-flux-kc)"
  echo "SKIP a pod in $SMOKE_NODE_NS (open egress) can't reach source-controller (control failed)"
else
  ok "a pod with the kustomize-controller labels reaches source-controller (control)"
  if [[ "$(reach "$SMOKE_NODE_NS" smoke-flux-outside)" == CLOSED ]]; then ok "a pod in $SMOKE_NODE_NS (open egress) can't reach source-controller"
  else bad "a pod in $SMOKE_NODE_NS (open egress) can't reach source-controller: open"; fi
fi

# Ready=True and the revision of a Flux object (kind/name in flux-system).
cond() { k -n "$N" get "$1" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status} {.status.artifact.revision}{.status.lastAppliedRevision}' 2>&1; }
# Wait up to $2 s until cond of $1 starts with "True" and contains $3.
wait_ready() {
  local i got
  for i in $(seq 1 "$2"); do
    got="$(cond "$1")"
    [[ "$got" == True* && "$got" == *"$3"* ]] && { echo "$got"; return 0; }
    ((i % 15 == 0)) && k -n "$N" annotate --overwrite "$1" "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1
    sleep 1
  done
  echo "$got"; return 1
}

# The deploy key's public half, for the SKIP below (the owner adds it in GitHub).
pub=""
secrets_readable "$N" && pub="$(k -n "$N" get secret lab-git -o jsonpath='{.data.identity\.pub}' 2>/dev/null | base64 -d 2>/dev/null)"

if [[ "$LAB_ENV" != e2e ]]; then
  # VM: GitRepository lab pulls main with the deploy key. Until the owner adds the key in GitHub,
  # GitHub rejects it: SKIP with the key to add. Any other failure is a FAIL.
  if got="$(wait_ready gitrepository/lab 60 "")"; then
    ok "GitRepository lab is Ready at ${got#True }"
    rev="${got#True }"
    for ks in flux-system lab-root; do
      if g="$(wait_ready "kustomization/$ks" 120 "$rev")"; then ok "Kustomization $ks is Ready at $rev"
      else bad "Kustomization $ks is Ready at $rev: $g"; fi
    done
  else
    msg="$(k -n "$N" get gitrepository lab -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}' 2>&1)"
    # go-git over x/crypto/ssh: "ssh: handshake failed: ssh: unable to authenticate, attempted
    # methods [none publickey], no supported methods remain" while GitHub doesn't know the key.
    objs="$(k -n "$N" get gitrepository/lab kustomization/flux-system kustomization/lab-root -o name 2>&1 | wc -l)"
    if [[ "$objs" != 3 ]]; then bad "clusters/vm applied: GitRepository lab, Kustomizations flux-system, lab-root exist: found $objs"; fi
    if [[ "$msg" == *"unable to authenticate"* || "$msg" == *"[none publickey]"* ]]; then
      echo "SKIP GitRepository lab is Ready: GitHub rejects the deploy key, add it (Settings → Deploy keys, read-only): $pub"
    else bad "GitRepository lab is Ready: $got: $msg"; fi
  fi
  echo "SKIP fixture apply and prune (e2e only)"
  exit $fail
fi

# (e2e): OCIRepository lab is Ready at the digest the registry serves for lab:e2e right now.
reg="${E2E_REGISTRY:-127.0.0.1:5055}"
digest="$(curl -fsS --noproxy '*' -o /dev/null -D - \
  -H 'Accept: application/vnd.oci.image.manifest.v1+json' "http://$reg/v2/lab/manifests/e2e" 2>&1 |
  tr -d '\r' | sed -n 's/^[Dd]ocker-[Cc]ontent-[Dd]igest: //p')"
if [[ "$digest" != sha256:* ]]; then bad "OCIRepository lab is Ready at the pushed digest: registry $reg has no lab:e2e"
elif ! got="$(wait_ready ocirepository/lab 90 "@$digest")"; then bad "OCIRepository lab is Ready at e2e@$digest: got '$got'"; fi

# (e2e): the fixture is applied from the artifact; emptied in the artifact, it is pruned.
if got="$(wait_ready kustomization/lab-fixture 90 "@$digest")" && k -n "$N" get configmap flux-fixture >/dev/null 2>&1; then
  ok "Kustomization lab-fixture is Ready and applied ConfigMap flux-fixture"
  if ! d2="$(e2e/push.sh --no-fixture 2>&1)"; then bad "re-push without the fixture: $d2"
  else
    wait_ready ocirepository/lab 90 "@$d2" >/dev/null
    k -n "$N" annotate --overwrite kustomization/lab-fixture "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null
    if k -n "$N" wait configmap/flux-fixture --for=delete --timeout=120s >/dev/null 2>&1; then
      ok "the fixture removed from the artifact is pruned (ConfigMap flux-fixture deleted)"
    else bad "the fixture removed from the artifact is pruned: still there; lab-fixture: $(cond kustomization/lab-fixture)"; fi
  fi
  # Restore, so a re-run (E2E_KEEP) starts from the tree as it is.
  if d3="$(e2e/push.sh 2>&1)" && wait_ready kustomization/lab-fixture 120 "@$d3" >/dev/null &&
    k -n "$N" get configmap flux-fixture >/dev/null 2>&1; then :
  else bad "restore: fixture back after re-pushing the tree: $(cond kustomization/lab-fixture)"; fi
else bad "Kustomization lab-fixture is Ready and applied ConfigMap flux-fixture: $got"; fi

# (e2e): Flux reverts drift on fields it applied (a manual scale, a hand-edited limit). Needs the
# Flux-managed oauth2-proxy and observability in this run: nightly `--all`, or name them with
# platform/flux. A PR's `--changed` run of platform/flux alone doesn't install them (they don't list
# it in deps), so there it SKIPs. Everything it changes is put back (drift_cleanup).
OP_NS=agents OP_DEP=oauth2-proxy OC_NS=observability OC_DEP=otel-collector
MEM_PATH=/spec/template/spec/containers/0/resources/limits/memory
oc_mem() { k -n "$OC_NS" get deployment "$OC_DEP" -o jsonpath='{.spec.template.spec.containers[0].resources.limits.memory}' 2>&1; } # lint-ok: the drift Flux must revert
op_reps() { k -n "$OP_NS" get deployment "$OP_DEP" -o jsonpath='{.spec.replicas}' 2>&1; }
set_mem() { k -n "$OC_NS" patch deployment "$OC_DEP" --type=json -p "[{\"op\":\"replace\",\"path\":\"$MEM_PATH\",\"value\":\"$1\"}]" >/dev/null; }
# Request a reconcile of a Flux object (kind/name in flux-system), as `flux reconcile` does.
nudge() { k -n "$N" annotate --overwrite "$1" "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1; }
# Poll up to $3 s until command $1 prints $2; prints the last value.
until_eq() {
  local i got
  for i in $(seq 1 "$3"); do got="$($1)"; [[ "$got" == "$2" ]] && break; sleep 1; done
  echo "$got"; [[ "$got" == "$2" ]]
}
# The Git values back (even if Flux didn't restore them), rollouts done.
# shellcheck disable=SC2329 # also invoked by the EXIT trap
drift_cleanup() {
  [[ "$(op_reps)" == 1 ]] || k -n "$OP_NS" scale deployment "$OP_DEP" --replicas=1 >/dev/null 2>&1
  [[ -z "${oc_want:-}" || "$(oc_mem)" == "$oc_want" ]] || set_mem "$oc_want" 2>/dev/null
  k -n "$OP_NS" rollout status deployment "$OP_DEP" --timeout=120s >/dev/null 2>&1
  k -n "$OC_NS" rollout status deployment "$OC_DEP" --timeout=120s >/dev/null 2>&1
  return 0
}
if ! k -n "$N" get kustomization/oauth2-proxy helmrelease/otel-collector >/dev/null 2>&1; then
  echo "SKIP drift checks: Kustomization oauth2-proxy or HelmRelease otel-collector not in this run"
else
  # The fixture restore pushed a new digest. A reconcile only applies once every dependsOn is Ready at
  # it, so bring the chain there first, in dependency order (as e2e.sh --reuse does); otherwise
  # each link waits for Flux's 30 s dependency retry and the 60 s budget measures that instead.
  # shellcheck source=scripts/lib/components.sh
  source ../../scripts/lib/components.sh
  # shellcheck source=scripts/lib/flux.sh
  source ../../scripts/lib/flux.sh
  rev="$(flux_expected_rev)" chain=ok
  for c in $(resolve_order platform/oauth2-proxy platform/observability); do
    flux_managed "$c" || continue
    out="$(flux_wait "$(flux_name "$c")" 300 "$rev")" || { chain="$(flux_name "$c"): $out"; break; }
  done
  [[ "$chain" == ok ]] || bad "setup: oauth2-proxy and observability and their deps Ready at ${rev:-?}: $chain"
  # The Git value of the limit, read while Flux is Ready (the HelmRelease applied it).
  oc_want=""
  wait_ready helmrelease/otel-collector 60 "" >/dev/null && oc_want="$(oc_mem)"
  trap 'cleanup; drift_cleanup' EXIT
  drift_cleanup # leftovers of an interrupted run

  # Kustomize-controller reverts a scale to 0 (replicas: 1 is in manifests/).
  if [[ "$(op_reps)" != 1 ]]; then bad "$OP_DEP starts at replicas 1: $(op_reps)"
  else
    k -n "$OP_NS" scale deployment "$OP_DEP" --replicas=0 >/dev/null
    nudge kustomization/oauth2-proxy
    if got="$(until_eq op_reps 1 60)"; then ok "Kustomization oauth2-proxy reverts kubectl scale --replicas=0 to 1 within 60 s"
    else bad "Kustomization oauth2-proxy reverts the scale within 60 s: replicas=$got; $(cond kustomization/oauth2-proxy)"; fi
  fi

  # Helm-controller drift detection (driftDetection.mode: enabled) restores a memory limit.
  drifted=200Mi; [[ "$oc_want" == "$drifted" ]] && drifted=192Mi
  if [[ "$oc_want" != *i ]]; then bad "$OC_DEP has a memory limit while HelmRelease otel-collector is Ready: '$oc_want'"
  else
    set_mem "$drifted"
    nudge helmrelease/otel-collector
    if got="$(until_eq oc_mem "$oc_want" 60)"; then ok "HelmRelease otel-collector reverts a hand-edited memory limit ($drifted) to $oc_want within 60 s"
    else bad "HelmRelease otel-collector reverts the memory limit within 60 s: $got, want $oc_want; $(cond helmrelease/otel-collector)"; fi
  fi

  # Put everything back and prove Flux is satisfied with the result.
  drift_cleanup
  nudge kustomization/oauth2-proxy; nudge helmrelease/otel-collector
  sleep 5
  if [[ "$(op_reps)" == 1 && "$(oc_mem)" == "$oc_want" ]] &&
    wait_ready kustomization/oauth2-proxy 60 "" >/dev/null && wait_ready helmrelease/otel-collector 60 "" >/dev/null; then
    ok "drift checks cleaned up: replicas 1, limit $oc_want, oauth2-proxy and otel-collector Ready"
  else bad "drift checks cleaned up: replicas=$(op_reps) limit=$(oc_mem); $(cond kustomization/oauth2-proxy); $(cond helmrelease/otel-collector)"; fi
fi

exit $fail
