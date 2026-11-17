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
# (no NetworkPolicy there).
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

# #138 AC6: Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/lib/flux.sh"
flux_ready infra/k3s || fail=1

exit $fail
