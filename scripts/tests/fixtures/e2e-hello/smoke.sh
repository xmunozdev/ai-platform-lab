#!/usr/bin/env bash
# One check per acceptance criterion; prints ok/FAIL per AC, runs all, exits non-zero on any FAIL.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }

# Fetch the page from a throwaway pod with the given name and labels (prints the body, if any).
# $3 = attempts. The policy controller adds a new pod to the allowed set a moment after it
# starts, so the allowed probe retries inside the same pod; a blocked probe tries once.
# Trying once is sound because hello's ingress (a long-lived pod) does the blocking, not the
# fresh probe's egress, which may still be open for a moment.
probe() {
  k -n tools run "$1" --rm -i --restart=Never --quiet --labels="$2" --image=busybox:1.37 \
    --overrides='{"spec":{"containers":[{"name":"'"$1"'","image":"busybox:1.37","command":["sh","-c","for i in '"$(seq -s ' ' "$3")"'; do wget -qO- -T 5 http://hello:8080 && exit; sleep 2; done; exit 1"],"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}}}]}}' \
    2>/dev/null
}

ac1=0
if probe smoke-client role=client 5 | grep -q "Welcome to nginx"; then
  ok "allowed client gets the page"; ac1=1
else bad "allowed client gets the page"; fi

# A "blocked" result only means something if the allowed path works (the allowed client is the control).
if ((ac1 == 0)); then
  echo "SKIP other pods are blocked by NetworkPolicy (the allowed client failed, so blocking proves nothing)"
elif probe smoke-other role=other 1 | grep -q "Welcome to nginx"; then
  bad "other pods are blocked by NetworkPolicy"
else ok "other pods are blocked by NetworkPolicy"; fi

exit $fail
