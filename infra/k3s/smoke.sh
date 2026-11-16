#!/usr/bin/env bash
# One check per acceptance criterion of #6 (namespaces, defaults, quotas, Pod Security) and #8
# (network baseline). The #6 test pods are server-side dry runs: admission (LimitRanger,
# ResourceQuota, PodSecurity) runs, nothing is stored. The #8 checks need real traffic, so they
# start short-lived pods (label smoke=k3s-net) and delete them on exit.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/lib/smoke.sh"
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }

NAMESPACES=(platform identity tools agents observability cert-manager flux-system)
declare -A QUOTA=([platform]=1536Mi [identity]=1536Mi [agents]=1536Mi [tools]=512Mi [observability]=512Mi [cert-manager]=768Mi [flux-system]=1536Mi)
IMAGE=busybox:1.37 # same as e2e-hello; server dry-run never pulls it
tmp="$(mktemp -d)"
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  rm -rf "$tmp"
  # Wait, so the next smoke.sh doesn't start while the policy controller handles this churn.
  k delete pod -A -l smoke=k3s-net --ignore-not-found --timeout=60s >/dev/null 2>&1
}
trap cleanup EXIT
RES='{.spec.containers[0].resources.requests.cpu}/{.spec.containers[0].resources.requests.memory} {.spec.containers[0].resources.limits.cpu}/{.spec.containers[0].resources.limits.memory}'

# Dry-run a pod in namespace $1 with extra container fields $2; prints the admitted pod's
# resources (requests cpu/memory, limits cpu/memory) on stdout, warnings/errors on stderr.
dry_pod() {
  k -n "$1" run "smoke-k3s" --image="$IMAGE" --restart=Never --dry-run=server -o jsonpath="$RES" \
    --overrides='{"spec":{"containers":[{"name":"c","image":"'"$IMAGE"'",'"$2"'}]}}'
}

# Memory quantity (plain bytes, k/M/G or Ki/Mi/Gi) -> whole Mi, rounded up.
to_mi() {
  local q="$1" n u
  n="${q%%[!0-9.]*}"; u="${q#"$n"}"
  case "$u" in
    Gi) awk -v n="$n" 'BEGIN{printf "%d", n*1024 + 0.999}' ;;
    Mi) awk -v n="$n" 'BEGIN{printf "%d", n + 0.999}' ;;
    Ki) awk -v n="$n" 'BEGIN{printf "%d", n/1024 + 0.999}' ;;
    G) awk -v n="$n" 'BEGIN{printf "%d", n*1e9/1048576 + 0.999}' ;;
    M) awk -v n="$n" 'BEGIN{printf "%d", n*1e6/1048576 + 0.999}' ;;
    k) awk -v n="$n" 'BEGIN{printf "%d", n*1e3/1048576 + 0.999}' ;;
    "") awk -v n="$n" 'BEGIN{printf "%d", n/1048576 + 0.999}' ;;
    *) echo "unknown quantity $q" >&2; return 1 ;;
  esac
}

for ns in "${NAMESPACES[@]}"; do
  # AC1: namespace exists with the Pod Security labels.
  labels="$(k get namespace "$ns" -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce} {.metadata.labels.pod-security\.kubernetes\.io/warn} {.metadata.labels.pod-security\.kubernetes\.io/audit}' 2>&1)"
  if [[ "$labels" == "baseline restricted restricted" ]]; then ok "#6 AC1 $ns exists with PSA enforce=baseline warn/audit=restricted"
  else bad "#6 AC1 $ns exists with PSA enforce=baseline warn/audit=restricted: got '$labels'"; fi

  # AC2: a container without resources gets the defaults (also the control for the rejections).
  # It breaks only `restricted` (root allowed, no seccomp, …), so it doubles as the AC4 warning case.
  admitted=0
  if res="$(dry_pod "$ns" '"command":["true"]' 2>"$tmp/$ns.err")"; then
    admitted=1
    if [[ "$res" == "50m/64Mi 500m/256Mi" ]]; then ok "#6 AC2 $ns container without resources gets 50m/64Mi, 500m/256Mi"
    else bad "#6 AC2 $ns container without resources gets 50m/64Mi, 500m/256Mi: got $res"; fi
  else bad "#6 AC2 $ns container without resources is admitted: $(tail -1 "$tmp/$ns.err")"; fi

  if ((admitted == 0)); then
    echo "SKIP #6 AC2/AC3/AC4 $ns rejections (the plain pod was not admitted, so a rejection proves nothing)"
  else
    # AC2: more than 2Gi memory is rejected by the LimitRange max.
    if err="$(dry_pod "$ns" '"resources":{"limits":{"memory":"3Gi"}}' 2>&1 >/dev/null)"; then
      bad "#6 AC2 $ns container asking 3Gi memory is rejected: admitted"
    elif grep -q "maximum memory usage" <<<"$err"; then ok "#6 AC2 $ns container asking 3Gi memory is rejected"
    else bad "#6 AC2 $ns container asking 3Gi memory is rejected: unexpected error: $err"; fi

    # AC3: quota values (keep QUOTA in sync with manifests/), and a limit 1Mi above what is
    # left of the quota right now is rejected.
    hard="$(k -n "$ns" get resourcequota memory -o jsonpath='{.spec.hard.requests\.memory} {.spec.hard.limits\.memory} {.spec.hard.pods}' 2>&1)"
    if [[ "$hard" == "${QUOTA[$ns]} ${QUOTA[$ns]} 20" ]]; then ok "#6 AC3 $ns quota requests/limits.memory ${QUOTA[$ns]}, pods 20"
    else bad "#6 AC3 $ns quota requests/limits.memory ${QUOTA[$ns]}, pods 20: got '$hard'"; fi
    read -r q_hard q_used < <(k -n "$ns" get resourcequota memory -o jsonpath='{.status.hard.limits\.memory} {.status.used.limits\.memory}')
    over=$(($(to_mi "$q_hard") - $(to_mi "${q_used:-0}") + 1))
    if ((over > 2048)); then
      echo "SKIP #6 AC3 $ns pod above the remaining quota is rejected (${over}Mi would break the 2Gi LimitRange max first)"
    elif err="$(dry_pod "$ns" '"resources":{"limits":{"memory":"'"$over"'Mi"}}' 2>&1 >/dev/null)"; then
      bad "#6 AC3 $ns pod above the remaining quota (${over}Mi) is rejected: admitted"
    elif grep -q "exceeded quota" <<<"$err"; then ok "#6 AC3 $ns pod above the remaining quota (${over}Mi) is rejected with 'exceeded quota'"
    else bad "#6 AC3 $ns pod above the remaining quota (${over}Mi) is rejected: unexpected error: $err"; fi

    # AC4: privileged is rejected (baseline enforced); breaking only restricted is a warning.
    if err="$(dry_pod "$ns" '"command":["true"],"securityContext":{"privileged":true}' 2>&1 >/dev/null)"; then
      bad "#6 AC4 $ns privileged pod is rejected: admitted"
    elif grep -q 'violates PodSecurity "baseline' <<<"$err"; then ok "#6 AC4 $ns privileged pod is rejected"
    else bad "#6 AC4 $ns privileged pod is rejected: unexpected error: $err"; fi
    if grep -q 'would violate PodSecurity "restricted' "$tmp/$ns.err"; then
      ok "#6 AC4 $ns pod breaking only restricted is admitted with a warning"
    else bad "#6 AC4 $ns pod breaking only restricted is admitted with a warning: no warning"; fi
  fi
done

# --- #8 network baseline ---
NGINX=nginxinc/nginx-unprivileged:1.29-alpine # same as e2e-hello
SETTLE=10 # seconds; see "New pods" in README.md
# Restricted-compliant container settings for the test pods ($1 = memory limit, $2 = uid).
spec_of() {
  echo '"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"'"$1"'"}},"securityContext":{"runAsNonRoot":true,"runAsUser":'"$2"',"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
}
# Start a long-lived test pod: namespace, name, image, command (JSON array), memory limit, uid.
start_pod() {
  k -n "$1" run "$2" --image="$3" --restart=Never --labels=smoke=k3s-net \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$3"'","command":'"$4"','"$(spec_of "$5" "$6")"'}]}}' \
    >/dev/null 2>"$tmp/$1-$2.err"
}
# Run shell command $3 in pod $2 of namespace $1; prints its output (stderr included).
in_pod() { k -n "$1" exec "$2" -- sh -c "$3" 2>&1; }

# Leftovers of an interrupted run would make `kubectl run` fail with AlreadyExists.
k delete pod -A -l smoke=k3s-net --ignore-not-found --timeout=60s >/dev/null 2>&1

# AC1: both baseline policies exist in every lab namespace, with exactly the expected spec.
DENY_WANT='{"podSelector":{},"policyTypes":["Ingress","Egress"]}'
DNS_WANT='{"egress":[{"ports":[{"port":53,"protocol":"UDP"},{"port":53,"protocol":"TCP"}],"to":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"kube-system"}},"podSelector":{"matchLabels":{"k8s-app":"kube-dns"}}}]}],"podSelector":{},"policyTypes":["Egress"]}'
for ns in "${NAMESPACES[@]}"; do
  got="$(k -n "$ns" get networkpolicy default-deny -o jsonpath='{.spec}' 2>&1)"
  if [[ "$got" == "$DENY_WANT" ]]; then ok "#8 AC1 $ns default-deny: all pods, Ingress and Egress, no rules"
  else bad "#8 AC1 $ns default-deny: all pods, Ingress and Egress, no rules: got '$got'"; fi
  got="$(k -n "$ns" get networkpolicy allow-dns -o jsonpath='{.spec}' 2>&1)"
  if [[ "$got" == "$DNS_WANT" ]]; then ok "#8 AC1 $ns allow-dns: egress UDP/TCP 53 to kube-dns in kube-system only"
  else bad "#8 AC1 $ns allow-dns: egress UDP/TCP 53 to kube-dns in kube-system only: got '$got'"; fi
done

# Test pods: a client in tools, web servers in platform and tools, a control client in lab-smoke
# (no NetworkPolicy there; the VM verify identity can't start pods in default, #142).
# Probes run from pods that have been up for $SETTLE s, never from fresh `kubectl run --rm` pods:
# the policy controller programs a new pod a moment after it starts, and until then it is open.
SLEEP='["sleep","600"]'
start_pod tools smoke-client "$IMAGE" "$SLEEP" 32Mi 65534
start_pod "$SMOKE_NODE_NS" smoke-control "$IMAGE" "$SLEEP" 32Mi 65534
start_pod platform smoke-web "$NGINX" '["nginx","-g","daemon off;"]' 64Mi 101
start_pod tools smoke-web "$NGINX" '["nginx","-g","daemon off;"]' 64Mi 101
ready() { k -n "$1" wait "pod/$2" --for=condition=Ready --timeout=120s >/dev/null 2>>"$tmp/$1-$2.err"; }
client=0; ready tools smoke-client && client=1
control=0; ready "$SMOKE_NODE_NS" smoke-control && control=1
web_ip() { ready "$1" smoke-web && k -n "$1" get pod smoke-web -o jsonpath='{.status.podIP}'; }
declare -A WEB_IP=([platform]="$(web_ip platform)" [tools]="$(web_ip tools)")
sleep "$SETTLE"

# AC2: DNS works from tools.
if ((client == 0)); then bad "#8 AC2 a pod in tools resolves kubernetes.default.svc.cluster.local: client pod not ready: $(tail -1 "$tmp/tools-smoke-client.err")"
elif out="$(in_pod tools smoke-client 'nslookup kubernetes.default.svc.cluster.local && echo RESOLVED')"; grep -q RESOLVED <<<"$out"; then
  ok "#8 AC2 a pod in tools resolves kubernetes.default.svc.cluster.local"
else bad "#8 AC2 a pod in tools resolves kubernetes.default.svc.cluster.local: $(tail -1 <<<"$out")"; fi

# Where a failed control must not hide a check: the VM and CI runners have everything it needs.
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }

# AC3: the tools client can't reach a web server in platform, nor one in tools. The client's own
# egress is already denied by default-deny, so this proves "can't reach", not the server-side
# ingress deny on its own (the AC asks for the former).
for ns in platform tools; do
  ip="${WEB_IP[$ns]}"
  # Control: the server answers on its own pod IP (local, no NetworkPolicy involved), so a
  # failed probe below means the network blocked it, not that the server was down.
  self=""; [[ -n "$ip" ]] && self="$(in_pod "$ns" smoke-web "wget -qO- -T 5 http://$ip:8080")"
  if ((client == 0)) || ! grep -q "Welcome to nginx" <<<"$self"; then
    msg="control: client or server not answering: $(tail -1 "$tmp/$ns-smoke-web.err")"
    if strict; then bad "#8 AC3 tools can't reach a web server in $ns: $msg"
    else echo "SKIP #8 AC3 tools can't reach a web server in $ns ($msg)"; fi
  elif out="$(in_pod tools smoke-client "wget -qO- -T 5 http://$ip:8080")"; grep -q "Welcome to nginx" <<<"$out"; then
    bad "#8 AC3 tools can't reach a web server in $ns: reached $ip:8080"
  else ok "#8 AC3 tools can't reach a web server in $ns"; fi
done

# AC4: no internet from tools. The control pod in lab-smoke (no policies) must get through, or the
# check proves nothing. A sandbox without direct internet SKIPs; CI runners and the VM must not.
INET='wget -q -T 10 -O /dev/null https://example.com && echo REACHED'
out=""; ((control == 1)) && out="$(in_pod "$SMOKE_NODE_NS" smoke-control "$INET")"
if ! grep -q REACHED <<<"$out"; then
  if strict; then
    bad "#8 AC4 tools can't reach the internet: control pod in $SMOKE_NODE_NS can't reach https://example.com either: $(tail -1 <<<"$out")"
  else echo "SKIP #8 AC4 tools can't reach the internet (control: no direct internet here)"; fi
elif ((client == 0)); then bad "#8 AC4 tools can't reach the internet: client pod not ready"
elif out="$(in_pod tools smoke-client "$INET")"; grep -q REACHED <<<"$out"; then
  bad "#8 AC4 tools can't reach the internet: reached https://example.com"
else ok "#8 AC4 tools can't reach the internet (a control pod in $SMOKE_NODE_NS can)"; fi

# --- #142 the VM verify identity lab-smoke and namespace lab-smoke ---
L=$SMOKE_NODE_NS
got="$(k get namespace $L -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}' 2>&1)"
pols="$(k get validatingadmissionpolicybinding lab-smoke-probes lab-smoke-writes lab-smoke-pods lab-smoke-exec -o name 2>&1 | wc -l)"
if [[ "$got" == privileged && "$pols" == 4 ]]; then ok "#142 AC4 namespace $L is PSA privileged and the 4 lab-smoke VAPs are bound"
else bad "#142 AC4 namespace $L is PSA privileged with the 4 VAPs bound: enforce='$got', bindings=$pols"; fi

# AC4: what lab-smoke may and may not do (SubjectAccessReviews: they work as any identity here,
# including lab-smoke itself on the VM). verb resource namespace group subresource -> want.
matrix=(
  "create pods platform - - yes" "create pods lab-smoke - - yes" "create pods agents - exec yes"
  "get pods observability - proxy yes" "list kustomizations - kustomize.toolkit.fluxcd.io - yes"
  "patch kustomizations flux-system kustomize.toolkit.fluxcd.io - yes" "get configmaps kube-system - - yes"
  "get secrets platform - - no" "get secrets identity - - no" "get secrets flux-system - - no"
  "get secrets kube-system - - no" "get secrets lab-smoke - - no" "list secrets - - - no"
  "delete deployments platform apps - no" "delete deployments agents apps - no"
  "patch deployments agents apps - no" "create networkpolicies agents networking.k8s.io - no"
  "create pods kube-system - - no" "create pods kube-system - exec no" "delete pods kube-system - - no"
  "create pods default - - no" "create rolebindings platform rbac.authorization.k8s.io - no"
  "impersonate serviceaccounts - - - no" "patch kustomizations flux-system kustomize.toolkit.fluxcd.io status no"
)
wrong=""
for m in "${matrix[@]}"; do
  read -r verb res ns grp sub want <<<"$m"
  [[ "$ns" == - ]] && ns=""; [[ "$grp" == - ]] && grp=""; [[ "$sub" == - ]] && sub=""
  got="$(can_as "$SMOKE_LAB_SA" "$verb" "$res" "$ns" "$grp" "$sub")"
  [[ "$got" == "$want" ]] || wrong+=" [$verb $res${sub:+/$sub} ${ns:-cluster}: $got, want $want]"
done
if [[ -z "$wrong" ]]; then ok "#142 AC4 lab-smoke: probe pods + exec in lab namespaces, reads, reconcile requests; no Secrets, no Deployment changes, nothing in kube-system (${#matrix[@]} checks)"
else bad "#142 AC4 lab-smoke can-i matrix:$wrong"; fi

# AC4: VAP lab-smoke-probes, as lab-smoke (server dry runs: admission runs, nothing is stored).
probe_try() { # extra pod-spec JSON, extra container JSON -> admission output
  as_lab -n $L run smoke-k3s-vap --image="$IMAGE" --restart=Never --dry-run=server -o name \
    --overrides='{"spec":{"hostNetwork":true,'"$SMOKE_NODE_POD"','"$1"'"containers":[{"name":"c","image":"'"$IMAGE"'","command":["true"],'"$2"'"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}'"${3:-}"'}}]}}' 2>&1
}
if [[ "$(probe_try "" "")" != pod/smoke-k3s-vap ]]; then
  bad "#142 AC4 lab-smoke may start a hostNetwork probe in $L (control): $(probe_try "" "" | tail -1)"
  echo "SKIP #142 AC4 VAP lab-smoke-probes denials (control failed)"
else
  ok "#142 AC4 lab-smoke may start a restricted hostNetwork probe in $L (control)"
  denied=""
  for c in 'hostPath|"volumes":[{"name":"h","hostPath":{"path":"/"}}],|' 'added capability||,"capabilities":{"drop":["ALL"],"add":["NET_ADMIN"]}' \
    'Secret env||' 'hostPID|"hostPID":true,|' 'token|"automountServiceAccountToken":true,|'; do
    IFS='|' read -r what pod ctr <<<"$c"
    env=""; [[ "$what" == "Secret env" ]] && env='"env":[{"name":"X","valueFrom":{"secretKeyRef":{"name":"x","key":"x"}}}],'
    if [[ "$what" == token ]]; then # a later key wins in the JSON object
      out="$(as_lab -n $L run smoke-k3s-vap --image="$IMAGE" --restart=Never --dry-run=server -o name \
        --overrides='{"spec":{"hostNetwork":true,'"$SMOKE_NODE_POD"',"automountServiceAccountToken":true,"containers":[{"name":"c","image":"'"$IMAGE"'","command":["true"],"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}}}]}}' 2>&1)"
    else out="$(probe_try "$pod" "$env" "$ctr")"; fi
    [[ "$out" == *"ValidatingAdmissionPolicy 'lab-smoke-"* && "$out" == *denied* ]] || denied+=" $what: $(tail -1 <<<"$out")"
  done
  if [[ -z "$denied" ]]; then ok "#142 AC4 VAP lab-smoke-probes denies hostPath, an added capability, Secret env, hostPID and a token in $L"
  else bad "#142 AC4 VAP lab-smoke-probes denies:$denied"; fi
fi

# AC4: VAPs lab-smoke-pods/-exec: no pod as a powerful ServiceAccount, no exec into app pods outside
# identity/agents (a controller's token would be a way around RBAC). Control: the default SA.
sa_try() { as_lab -n flux-system run smoke-k3s-sa --image="$IMAGE" --restart=Never --dry-run=server -o name \
  --overrides='{"spec":{'"$1"'"containers":[{"name":"c","image":"'"$IMAGE"'","command":["true"]}]}}' 2>&1; }
ctl="$(sa_try "")"; esc="$(sa_try '"serviceAccountName":"kustomize-controller",')"
if [[ "$(tail -1 <<<"$ctl")" != pod/smoke-k3s-sa ]]; then bad "#142 AC4 lab-smoke may start a probe in flux-system (control): $ctl"
elif [[ "$esc" == *lab-smoke-pods* ]]; then ok "#142 AC4 lab-smoke can't start a pod as ServiceAccount kustomize-controller"
else bad "#142 AC4 lab-smoke can't start a pod as kustomize-controller: $esc"; fi
if ! k -n flux-system get deployment kustomize-controller >/dev/null 2>&1; then echo "SKIP #142 AC4 exec into a controller (no Flux in this run)"
else
  out="$(as_lab -n flux-system exec deploy/kustomize-controller -- true 2>&1)"
  if [[ "$out" == *lab-smoke-exec* ]]; then ok "#142 AC4 lab-smoke can't exec into kustomize-controller"
  else bad "#142 AC4 lab-smoke can't exec into kustomize-controller: $out"; fi
fi

# AC4: VAP lab-smoke-writes: lab-smoke may request a reconcile, never change a Flux object's spec.
if ! k -n flux-system get kustomization infra-k3s >/dev/null 2>&1; then
  echo "SKIP #142 AC4 VAP lab-smoke-writes (no Kustomization infra-k3s: Flux isn't applying this run)"
else
  req="$(as_lab -n flux-system annotate --overwrite --dry-run=server kustomization/infra-k3s "reconcile.fluxcd.io/requestedAt=smoke-$(date +%s)" 2>&1)"
  spec="$(as_lab -n flux-system patch --dry-run=server kustomization/infra-k3s --type=merge -p '{"spec":{"suspend":true}}' 2>&1)"
  own="$(as_lab -n flux-system patch --dry-run=server kustomization/infra-k3s --type=merge -p '{"metadata":{"ownerReferences":[{"apiVersion":"v1","kind":"ConfigMap","name":"x","uid":"00000000-0000-0000-0000-000000000000"}]}}' 2>&1)"
  if [[ "$req" != *annotated* ]]; then bad "#142 AC4 lab-smoke may request a reconcile (control): $req"
  elif [[ "$spec" == *lab-smoke-writes* && "$own" == *lab-smoke-writes* ]]; then ok "#142 AC4 lab-smoke may request a reconcile but not change a Kustomization's spec or owners"
  else bad "#142 AC4 lab-smoke can't change a Kustomization's spec or owners: $spec / $own"; fi
fi

# #138 AC6: Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/lib/flux.sh"
flux_ready infra/k3s || fail=1

exit $fail
