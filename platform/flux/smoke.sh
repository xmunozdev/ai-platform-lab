#!/usr/bin/env bash
# #136: Flux source, kustomize and helm controllers in flux-system (ADR 0021). One check per AC;
# AC4/AC5 need the e2e source (scripts/e2e.sh pushes the tree); on the VM, GitRepository `lab`
# is checked instead (#137), and SKIPs until the owner adds the deploy key. Probes carry smoke=flux.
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
CONTROLLERS=(source-controller kustomize-controller helm-controller)
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=flux --ignore-not-found --timeout=60s >/dev/null 2>&1
  # Left by an older run (before #142 the outside probe needed a temporary egress policy).
  k -n agents delete networkpolicy smoke-flux-egress --ignore-not-found >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# AC1: images are the ones of the vendored export, every container has requests and limits.
version="$(sed -n 's/^# Flux Version: //p' manifests/gotk-components.yaml)"
for d in "${CONTROLLERS[@]}"; do
  want="$(grep -oE "ghcr.io/fluxcd/$d:v[0-9.]+" manifests/gotk-components.yaml | head -1)"
  got="$(k -n "$N" get deployment "$d" -o jsonpath='{.spec.template.spec.containers[*].image}' 2>&1)"
  if [[ -n "$want" && "$got" == "$want" ]]; then ok "AC1 $d runs $want (Flux $version)"
  else bad "AC1 $d runs the pinned image: want '$want', got '$got'"; fi
done
missing="$(k -n "$N" get pods -l 'app in (source-controller,kustomize-controller,helm-controller)' -o json 2>&1 | python3 -c 'import json,sys
for p in json.load(sys.stdin)["items"]:
    for c in p["spec"].get("initContainers", []) + p["spec"]["containers"]:
        r = c.get("resources", {})
        if not all(r.get(a, {}).get(b) for a in ("requests", "limits") for b in ("cpu", "memory")):
            print(p["metadata"]["name"] + "/" + c["name"])' 2>&1)"
if [[ -z "$missing" ]]; then ok "AC1 every controller container has CPU/memory requests and limits"
else bad "AC1 every controller container has requests and limits: missing $missing"; fi

# AC2: the infra/k3s baseline (infra/k3s smoke checks the values) and no upstream allow-all.
got="$(k get namespace "$N" -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}' 2>&1)"
pols="$(k -n "$N" get networkpolicy -o name 2>&1 | sort | tr '\n' ' ')"
quota="$(k -n "$N" get resourcequota memory -o name 2>&1)"
want_pols="networkpolicy.networking.k8s.io/allow-dns networkpolicy.networking.k8s.io/default-deny "
want_pols+="networkpolicy.networking.k8s.io/flux-api networkpolicy.networking.k8s.io/flux-artifact-fetch "
want_pols+="networkpolicy.networking.k8s.io/flux-artifacts "
[[ "$LAB_ENV" == e2e ]] && want_pols+="networkpolicy.networking.k8s.io/flux-e2e-registry "
want_pols+="networkpolicy.networking.k8s.io/flux-source-egress "
if [[ "$got" == baseline && "$quota" == resourcequota/memory && "$pols" == "$want_pols" ]]; then
  ok "AC2 $N has PSA baseline, quota memory, default-deny + DNS and only the Flux policies"
else bad "AC2 $N baseline: enforce=$got quota=$quota netpols=[$pols]"; fi

# AC2: a pod in another namespace can't reach source-controller's artifact server; a pod with the
# kustomize-controller labels can (control). Long-lived probes, programmed for $SETTLE s first.
# The outside probe runs in lab-smoke, which has no NetworkPolicy (its egress is open), so what
# blocks it is flux-system's ingress rule (#142: no temporary NetworkPolicy, lab-smoke can't make one).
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
  bad "AC2 a pod with the kustomize-controller labels reaches source-controller (control): $(fetch "$N" smoke-flux-kc)"
  echo "SKIP AC2 a pod in $SMOKE_NODE_NS (open egress) can't reach source-controller (control failed)"
else
  ok "AC2 a pod with the kustomize-controller labels reaches source-controller (control)"
  if [[ "$(reach "$SMOKE_NODE_NS" smoke-flux-outside)" == CLOSED ]]; then ok "AC2 a pod in $SMOKE_NODE_NS (open egress) can't reach source-controller"
  else bad "AC2 a pod in $SMOKE_NODE_NS (open egress) can't reach source-controller: open"; fi
fi

# AC3: controllers Available, Flux CRDs Established.
for d in "${CONTROLLERS[@]}"; do
  got="$(k -n "$N" get deployment "$d" -o jsonpath='{.status.conditions[?(@.type=="Available")].status} {.status.readyReplicas}' 2>&1)"
  if [[ "$got" =~ ^True\ [1-9] ]]; then ok "AC3 Deployment $d is Available"
  else bad "AC3 Deployment $d is Available: $got"; fi
done
mapfile -t crds < <(kubectl kustomize manifests | sed -n '/^kind: CustomResourceDefinition/,/^---/s/^  name: //p')
notest=""
for c in "${crds[@]}"; do
  [[ "$(k get crd "$c" -o jsonpath='{.status.conditions[?(@.type=="Established")].status}' 2>&1)" == True ]] || notest+=" $c"
done
if ((${#crds[@]} > 0)) && [[ -z "$notest" ]]; then ok "AC3 all ${#crds[@]} Flux CRDs are Established"
else bad "AC3 Flux CRDs are Established: not established:${notest:- (no CRDs found)}"; fi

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

# #137: Secret lab-git (deploy key) has its three keys and the pinned GitHub host key. Values are
# never printed; only the public key, which the owner adds in GitHub.
pub=""
if ! secrets_readable "$N"; then echo "SKIP #137 AC1 Secret lab-git keys ($SMOKE_NO_SECRETS; AC4 GitRepository lab Ready proves the key works)"
else
  keys="$(k -n "$N" get secret lab-git -o jsonpath='{.data}' 2>&1 | python3 -c 'import json,sys; print(" ".join(sorted(json.load(sys.stdin))))' 2>&1)"
  pub="$(k -n "$N" get secret lab-git -o jsonpath='{.data.identity\.pub}' 2>/dev/null | base64 -d 2>/dev/null)"
  kh="$(k -n "$N" get secret lab-git -o jsonpath='{.data.known_hosts}' 2>/dev/null | base64 -d 2>/dev/null)"
  if [[ "$keys" == "identity identity.pub known_hosts" && "$pub" == ssh-ed25519\ * && "$kh" == "$(grep -v '^#' github-known-hosts)" ]]; then
    ok "#137 AC1 Secret lab-git has an ed25519 deploy key and GitHub's pinned host key"
  else bad "#137 AC1 Secret lab-git has identity, identity.pub (ed25519), known_hosts (pinned): keys=[$keys] pub=${pub:0:12}"; fi
fi

if [[ "$LAB_ENV" != e2e ]]; then
  # VM: GitRepository lab pulls main with the deploy key. Until the owner adds the key in GitHub,
  # GitHub rejects it: SKIP with the key to add. Any other failure is a FAIL.
  if got="$(wait_ready gitrepository/lab 60 "")"; then
    ok "AC4 GitRepository lab is Ready at ${got#True }"
    rev="${got#True }"
    for ks in flux-system lab-root; do
      if g="$(wait_ready "kustomization/$ks" 120 "$rev")"; then ok "#137 AC3 Kustomization $ks is Ready at $rev"
      else bad "#137 AC3 Kustomization $ks is Ready at $rev: $g"; fi
    done
  else
    msg="$(k -n "$N" get gitrepository lab -o jsonpath='{.status.conditions[?(@.type=="Ready")].message}' 2>&1)"
    # go-git over x/crypto/ssh: "ssh: handshake failed: ssh: unable to authenticate, attempted
    # methods [none publickey], no supported methods remain" while GitHub doesn't know the key.
    objs="$(k -n "$N" get gitrepository/lab kustomization/flux-system kustomization/lab-root -o name 2>&1 | wc -l)"
    if [[ "$objs" != 3 ]]; then bad "#137 AC2 clusters/vm applied: GitRepository lab, Kustomizations flux-system, lab-root exist: found $objs"; fi
    if [[ "$msg" == *"unable to authenticate"* || "$msg" == *"[none publickey]"* ]]; then
      echo "SKIP AC4 GitRepository lab is Ready: GitHub rejects the deploy key, add it (Settings → Deploy keys, read-only): $pub"
    else bad "AC4 GitRepository lab is Ready: $got: $msg"; fi
  fi
  echo "SKIP AC5 fixture apply and prune (e2e only)"
  exit $fail
fi

# AC4 (e2e): OCIRepository lab is Ready at the digest the registry serves for lab:e2e right now.
reg="${E2E_REGISTRY:-127.0.0.1:5055}"
digest="$(curl -fsS --noproxy '*' -o /dev/null -D - \
  -H 'Accept: application/vnd.oci.image.manifest.v1+json' "http://$reg/v2/lab/manifests/e2e" 2>&1 |
  tr -d '\r' | sed -n 's/^[Dd]ocker-[Cc]ontent-[Dd]igest: //p')"
if [[ "$digest" != sha256:* ]]; then bad "AC4 OCIRepository lab is Ready at the pushed digest: registry $reg has no lab:e2e"
elif got="$(wait_ready ocirepository/lab 90 "@$digest")"; then ok "AC4 OCIRepository lab is Ready at e2e@$digest"
else bad "AC4 OCIRepository lab is Ready at e2e@$digest: got '$got'"; fi

# AC5 (e2e): the fixture is applied from the artifact; emptied in the artifact, it is pruned.
if got="$(wait_ready kustomization/lab-fixture 90 "@$digest")" && k -n "$N" get configmap flux-fixture >/dev/null 2>&1; then
  ok "AC5 Kustomization lab-fixture is Ready and applied ConfigMap flux-fixture"
  if ! d2="$(e2e/push.sh --no-fixture 2>&1)"; then bad "AC5 re-push without the fixture: $d2"
  else
    wait_ready ocirepository/lab 90 "@$d2" >/dev/null
    k -n "$N" annotate --overwrite kustomization/lab-fixture "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null
    if k -n "$N" wait configmap/flux-fixture --for=delete --timeout=120s >/dev/null 2>&1; then
      ok "AC5 the fixture removed from the artifact is pruned (ConfigMap flux-fixture deleted)"
    else bad "AC5 the fixture removed from the artifact is pruned: still there; lab-fixture: $(cond kustomization/lab-fixture)"; fi
  fi
  # Restore, so a re-run (E2E_KEEP) starts from the tree as it is.
  if d3="$(e2e/push.sh 2>&1)" && wait_ready kustomization/lab-fixture 120 "@$d3" >/dev/null &&
    k -n "$N" get configmap flux-fixture >/dev/null 2>&1; then :
  else bad "AC5 restore: fixture back after re-pushing the tree: $(cond kustomization/lab-fixture)"; fi
else bad "AC5 Kustomization lab-fixture is Ready and applied ConfigMap flux-fixture: $got"; fi

# #145 (e2e): Flux reverts drift on fields it applied and keeps fields it never set, except that
# kustomize-controller takes over kubectl's own field managers (kubectl, kubectl-label, …), so
# what plain kubectl added to a Kustomization's object goes too (Flux docs). Needs the
# Flux-managed oauth2-proxy and observability in this run: nightly `--all`, or name them with
# platform/flux. A PR's `--changed` run of platform/flux alone doesn't install them (they don't list
# it in deps), so there it SKIPs. Everything it changes is put back (drift_cleanup).
DRIFT_LABEL=smoke-flux-drift # set with kubectl's default field manager
OTHER_LABEL=smoke-flux-other # set with field manager smoke-flux (a tool or controller)
OP_NS=agents OP_DEP=oauth2-proxy OC_NS=observability OC_DEP=otel-collector
MEM_PATH=/spec/template/spec/containers/0/resources/limits/memory
oc_mem() { k -n "$OC_NS" get deployment "$OC_DEP" -o jsonpath='{.spec.template.spec.containers[0].resources.limits.memory}' 2>&1; }
op_reps() { k -n "$OP_NS" get deployment "$OP_DEP" -o jsonpath='{.spec.replicas}' 2>&1; }
label() { k -n "$1" get deployment "$2" -o jsonpath="{.metadata.labels.${3:-$DRIFT_LABEL}}" 2>&1; }
set_mem() { k -n "$OC_NS" patch deployment "$OC_DEP" --type=json -p "[{\"op\":\"replace\",\"path\":\"$MEM_PATH\",\"value\":\"$1\"}]" >/dev/null; }
# Request a reconcile of a Flux object (kind/name in flux-system), as `flux reconcile` does.
nudge() { k -n "$N" annotate --overwrite "$1" "reconcile.fluxcd.io/requestedAt=$(date +%s%N)" >/dev/null 2>&1; }
# Poll up to $3 s until command $1 prints $2; prints the last value.
until_eq() {
  local i got
  for i in $(seq 1 "$3"); do got="$($1)"; [[ "$got" == "$2" ]] && break; sleep 1; done
  echo "$got"; [[ "$got" == "$2" ]]
}
# AC5: no hand-made label, the Git values back (even if Flux didn't restore them), rollouts done.
# shellcheck disable=SC2329 # also invoked by the EXIT trap
drift_cleanup() {
  k -n "$OP_NS" label deployment "$OP_DEP" "$DRIFT_LABEL-" "$OTHER_LABEL-" >/dev/null 2>&1
  k -n "$OC_NS" label deployment "$OC_DEP" "$DRIFT_LABEL-" >/dev/null 2>&1
  [[ "$(op_reps)" == 1 ]] || k -n "$OP_NS" scale deployment "$OP_DEP" --replicas=1 >/dev/null 2>&1
  [[ -z "${oc_want:-}" || "$(oc_mem)" == "$oc_want" ]] || set_mem "$oc_want" 2>/dev/null
  k -n "$OP_NS" rollout status deployment "$OP_DEP" --timeout=120s >/dev/null 2>&1
  k -n "$OC_NS" rollout status deployment "$OC_DEP" --timeout=120s >/dev/null 2>&1
  return 0
}
if ! k -n "$N" get kustomization/oauth2-proxy helmrelease/otel-collector >/dev/null 2>&1; then
  echo "SKIP #145 drift checks: Kustomization oauth2-proxy or HelmRelease otel-collector not in this run"
else
  # AC5's restore pushed a new digest. A reconcile only applies once every dependsOn is Ready at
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
  [[ "$chain" == ok ]] || bad "#145 setup: oauth2-proxy and observability and their deps Ready at ${rev:-?}: $chain"
  # The Git value of the limit, read while Flux is Ready (the HelmRelease applied it).
  oc_want=""
  wait_ready helmrelease/otel-collector 60 "" >/dev/null && oc_want="$(oc_mem)"
  trap 'cleanup; drift_cleanup' EXIT
  drift_cleanup # leftovers of an interrupted run
  # AC3 setup: labels Flux never set, on both Deployments.
  k -n "$OP_NS" label --overwrite deployment "$OP_DEP" "$DRIFT_LABEL=manual" >/dev/null
  k -n "$OP_NS" label --overwrite --field-manager=smoke-flux deployment "$OP_DEP" "$OTHER_LABEL=manual" >/dev/null
  k -n "$OC_NS" label --overwrite deployment "$OC_DEP" "$DRIFT_LABEL=manual" >/dev/null

  # AC1: kustomize-controller reverts a scale to 0 (replicas: 1 is in manifests/).
  if [[ "$(op_reps)" != 1 ]]; then bad "#145 AC1 $OP_DEP starts at replicas 1: $(op_reps)"
  else
    k -n "$OP_NS" scale deployment "$OP_DEP" --replicas=0 >/dev/null
    nudge kustomization/oauth2-proxy
    if got="$(until_eq op_reps 1 60)"; then ok "#145 AC1 Kustomization oauth2-proxy reverts kubectl scale --replicas=0 to 1 within 60 s"
    else bad "#145 AC1 Kustomization oauth2-proxy reverts the scale within 60 s: replicas=$got; $(cond kustomization/oauth2-proxy)"; fi
    # Asserted both ways, so a Flux upgrade that changes either shows up.
    if [[ "$(label "$OP_NS" "$OP_DEP" "$OTHER_LABEL")" == manual ]]; then ok "#145 AC3 a label set by another field manager on $OP_DEP survives the Kustomization reconcile"
    else bad "#145 AC3 a label set by another field manager on $OP_DEP survives the Kustomization reconcile: gone"; fi
    if [[ -z "$(label "$OP_NS" "$OP_DEP")" ]]; then ok "#145 AC3 a label added with plain kubectl on $OP_DEP is removed (kustomize-controller takes over kubectl's managers)"
    else bad "#145 AC3 a label added with plain kubectl on $OP_DEP is removed by the Kustomization reconcile: still there (Flux behaviour changed: update docs/architecture.md §2.2)"; fi
  fi

  # AC2: helm-controller drift detection (driftDetection.mode: enabled) restores a memory limit.
  drifted=200Mi; [[ "$oc_want" == "$drifted" ]] && drifted=192Mi
  if [[ "$oc_want" != *i ]]; then bad "#145 AC2 $OC_DEP has a memory limit while HelmRelease otel-collector is Ready: '$oc_want'"
  else
    set_mem "$drifted"
    nudge helmrelease/otel-collector
    if got="$(until_eq oc_mem "$oc_want" 60)"; then ok "#145 AC2 HelmRelease otel-collector reverts a hand-edited memory limit ($drifted) to $oc_want within 60 s"
    else bad "#145 AC2 HelmRelease otel-collector reverts the memory limit within 60 s: $got, want $oc_want; $(cond helmrelease/otel-collector)"; fi
    if [[ "$(label "$OC_NS" "$OC_DEP")" == manual ]]; then ok "#145 AC3 a label added with plain kubectl on $OC_DEP survives helm-controller's drift correction"
    else bad "#145 AC3 a label added with plain kubectl on $OC_DEP survives helm-controller's drift correction: gone"; fi
  fi

  # AC5: put everything back and prove Flux is satisfied with the result.
  drift_cleanup
  nudge kustomization/oauth2-proxy; nudge helmrelease/otel-collector
  sleep 5
  left="$(label "$OP_NS" "$OP_DEP")$(label "$OP_NS" "$OP_DEP" "$OTHER_LABEL")$(label "$OC_NS" "$OC_DEP")"
  if [[ -z "$left" && "$(op_reps)" == 1 && "$(oc_mem)" == "$oc_want" ]] &&
    wait_ready kustomization/oauth2-proxy 60 "" >/dev/null && wait_ready helmrelease/otel-collector 60 "" >/dev/null; then
    ok "#145 AC5 drift checks cleaned up: no label, replicas 1, limit $oc_want, oauth2-proxy and otel-collector Ready"
  else bad "#145 AC5 drift checks cleaned up: label='$left' replicas=$(op_reps) limit=$(oc_mem); $(cond kustomization/oauth2-proxy); $(cond helmrelease/otel-collector)"; fi
fi

exit $fail
