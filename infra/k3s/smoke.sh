#!/usr/bin/env bash
# One check per acceptance criterion of #6. Every test pod is a server-side dry run: admission
# (LimitRanger, ResourceQuota, PodSecurity) runs, nothing is stored, nothing to clean up.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }

NAMESPACES=(platform identity tools agents observability)
declare -A QUOTA=([platform]=1536Mi [identity]=1536Mi [agents]=1536Mi [tools]=512Mi [observability]=512Mi)
IMAGE=busybox:1.37 # same as e2e-hello; server dry-run never pulls it
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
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
  if [[ "$labels" == "baseline restricted restricted" ]]; then ok "AC1 $ns exists with PSA enforce=baseline warn/audit=restricted"
  else bad "AC1 $ns exists with PSA enforce=baseline warn/audit=restricted: got '$labels'"; fi

  # AC2: a container without resources gets the defaults (also the control for the rejections).
  # It breaks only `restricted` (root allowed, no seccomp, …), so it doubles as the AC4 warning case.
  admitted=0
  if res="$(dry_pod "$ns" '"command":["true"]' 2>"$tmp/$ns.err")"; then
    admitted=1
    if [[ "$res" == "50m/64Mi 500m/256Mi" ]]; then ok "AC2 $ns container without resources gets 50m/64Mi, 500m/256Mi"
    else bad "AC2 $ns container without resources gets 50m/64Mi, 500m/256Mi: got $res"; fi
  else bad "AC2 $ns container without resources is admitted: $(tail -1 "$tmp/$ns.err")"; fi

  if ((admitted == 0)); then
    echo "SKIP AC2/AC3/AC4 $ns rejections (the plain pod was not admitted, so a rejection proves nothing)"
  else
    # AC2: more than 2Gi memory is rejected by the LimitRange max.
    if err="$(dry_pod "$ns" '"resources":{"limits":{"memory":"3Gi"}}' 2>&1 >/dev/null)"; then
      bad "AC2 $ns container asking 3Gi memory is rejected: admitted"
    elif grep -q "maximum memory usage" <<<"$err"; then ok "AC2 $ns container asking 3Gi memory is rejected"
    else bad "AC2 $ns container asking 3Gi memory is rejected: unexpected error: $err"; fi

    # AC3: quota values (keep QUOTA in sync with manifests/), and a limit 1Mi above what is
    # left of the quota right now is rejected.
    hard="$(k -n "$ns" get resourcequota memory -o jsonpath='{.spec.hard.requests\.memory} {.spec.hard.limits\.memory} {.spec.hard.pods}' 2>&1)"
    if [[ "$hard" == "${QUOTA[$ns]} ${QUOTA[$ns]} 20" ]]; then ok "AC3 $ns quota requests/limits.memory ${QUOTA[$ns]}, pods 20"
    else bad "AC3 $ns quota requests/limits.memory ${QUOTA[$ns]}, pods 20: got '$hard'"; fi
    read -r q_hard q_used < <(k -n "$ns" get resourcequota memory -o jsonpath='{.status.hard.limits\.memory} {.status.used.limits\.memory}')
    over=$(($(to_mi "$q_hard") - $(to_mi "${q_used:-0}") + 1))
    if ((over > 2048)); then
      echo "SKIP AC3 $ns pod above the remaining quota is rejected (${over}Mi would break the 2Gi LimitRange max first)"
    elif err="$(dry_pod "$ns" '"resources":{"limits":{"memory":"'"$over"'Mi"}}' 2>&1 >/dev/null)"; then
      bad "AC3 $ns pod above the remaining quota (${over}Mi) is rejected: admitted"
    elif grep -q "exceeded quota" <<<"$err"; then ok "AC3 $ns pod above the remaining quota (${over}Mi) is rejected with 'exceeded quota'"
    else bad "AC3 $ns pod above the remaining quota (${over}Mi) is rejected: unexpected error: $err"; fi

    # AC4: privileged is rejected (baseline enforced); breaking only restricted is a warning.
    if err="$(dry_pod "$ns" '"command":["true"],"securityContext":{"privileged":true}' 2>&1 >/dev/null)"; then
      bad "AC4 $ns privileged pod is rejected: admitted"
    elif grep -q 'violates PodSecurity "baseline' <<<"$err"; then ok "AC4 $ns privileged pod is rejected"
    else bad "AC4 $ns privileged pod is rejected: unexpected error: $err"; fi
    if grep -q 'would violate PodSecurity "restricted' "$tmp/$ns.err"; then
      ok "AC4 $ns pod breaking only restricted is admitted with a warning"
    else bad "AC4 $ns pod breaking only restricted is admitted with a warning: no warning"; fi
  fi
done

exit $fail
