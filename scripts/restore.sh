#!/usr/bin/env bash
# Puts a service's data back from a nightly copy on the cluster. The owner runs it (on the VM, from
# /srv/ai-platform-lab/current); smoke.py runs the same on k3d. The service is down meanwhile, and what it wrote
# since the copy is lost (it stays in before-restore-* next to the copies).
#   scripts/restore.sh keycloak|open-webui|workflows          the newest copy
#   scripts/restore.sh keycloak|open-webui|workflows <copy>   that one; a wrong name lists the copies and changes no data
# Env: KUBE_CONTEXT (default: kubectl's current one); FORCE=1 goes on when the data as it is can't be saved first.
set -euo pipefail
usage() { sed -n '2,7s/^# \{0,1\}//p' "$0" >&2; exit 2; }
[[ $# -eq 1 || $# -eq 2 ]] || usage
# rerun: the Job that applies what Git says to the service's data; the copy may be older than Git.
case "$1" in
  keycloak) ns=identity deploy=keycloak rerun=keycloak-realm-contoso ;;
  open-webui|workflows) ns=agents deploy="$1" rerun="" ;;
  *) usage ;;
esac
job="$deploy-restore-$(date +%s)"
k() { kubectl ${KUBE_CONTEXT:+--context "$KUBE_CONTEXT"} -n "$ns" "$@"; }
# Flux leaves a Deployment with this annotation alone, else it starts the service again halfway.
scale() { k patch deployment "$deploy" --type=merge -p "{\"metadata\":{\"annotations\":{\"kustomize.toolkit.fluxcd.io/reconcile\":$2}},\"spec\":{\"replicas\":$1}}" >/dev/null; }
start() {
  for _ in 1 2 3 4 5 6; do
    scale 1 null && return
    sleep 5
  done
  echo "$deploy IS STILL DOWN and Flux leaves it alone. Start it: kubectl -n $ns annotate deployment $deploy kustomize.toolkit.fluxcd.io/reconcile- && kubectl -n $ns scale deployment $deploy --replicas=1" >&2
  return 1
}
state=none # of the job: none, running, failed, complete
# However this ends (Ctrl-C, a lost connection): never the service and a running restore at once.
# shellcheck disable=SC2329 # invoked by the EXIT trap
finish() {
  trap '' INT HUP TERM
  if [[ "$state" == running ]]; then
    k delete job "$job" --ignore-not-found --wait=true --cascade=foreground --timeout=120s >/dev/null || true
    echo "interrupted: the restore may or may not have happened; run it again" >&2 || true
  fi
  start
}
trap finish EXIT

scale 0 '"disabled"'
k wait pod -l "app=$deploy" --for=delete --timeout=120s >/dev/null
state=running
# set env prints nothing when it changes nothing: FORCE is in no manifest, so there is always a change.
k create job "$job" --from="cronjob/$deploy-restore" --dry-run=client -o json |
  k set env --local -f - "COPY=${2:-}" "FORCE=${FORCE:-}" -o json | k create -f - >/dev/null
for _ in $(seq 1 130); do # the job's own deadline is 10 minutes
  case "$(k get job "$job" -o jsonpath='{range .status.conditions[*]}{.type}={.status} {end}' || true)" in
    *Complete=True*) state=complete; break ;;
    *Failed=True*) state=failed; break ;;
  esac
  sleep 5
done
k logs "job/$job" --tail=20 || true
[[ "$state" == complete ]] || { echo "restore $state: see its log above" >&2; exit 1; }
start
trap - EXIT
k rollout status "deployment/$deploy" --timeout=600s || {
  echo "$deploy has its data back but isn't ready yet.${rerun:+ Once it is: kubectl -n $ns delete job $rerun (Flux makes it again, with what Git says now)}" >&2
  exit 1
}
if [[ -n "$rerun" ]]; then
  k delete job "$rerun" --ignore-not-found --wait=true >/dev/null
  k -n flux-system annotate kustomization.kustomize.toolkit.fluxcd.io "$deploy" "reconcile.fluxcd.io/requestedAt=$(date +%s)" --overwrite >/dev/null
  for _ in $(seq 1 90); do # Flux makes it again
    k wait "job/$rerun" --for=condition=complete --timeout=10s >/dev/null 2>&1 && { echo "$rerun applied what Git says"; exit 0; }
    sleep 5
  done
  echo "$rerun isn't complete: what changed in Git since the copy may be missing" >&2
  exit 1
fi
