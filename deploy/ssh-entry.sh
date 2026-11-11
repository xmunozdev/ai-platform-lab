#!/usr/bin/env bash
# Forced command for the deploy key (ADR 0008, 0010). Installed root-owned by bootstrap-vm.sh as
# /usr/local/lib/ai-platform-lab/ssh-entry; the deploy user can't change it. The SSH client asks
# for one of these, and nothing else runs:
#   deploy <40-hex sha>   repo tarball (tar.gz) on stdin -> releases/<sha>, then its deploy/deploy.sh
#   inspect <namespace>   read-only: pods, warning events, describe + logs of unhealthy pods
#   status                node, k3s version, current release, pods per namespace
set -euo pipefail

LAB_HOME="${LAB_HOME:-/srv/ai-platform-lab}"
NAMESPACES="platform identity tools agents observability cert-manager kube-system"
export PATH="$LAB_HOME/bin:$PATH"

die() { echo "ssh-entry: $*" >&2; exit 2; }
read -r verb arg extra <<<"${SSH_ORIGINAL_COMMAND:-}" || true
[[ -z "${extra:-}" ]] || die "too many arguments"

case "${verb:-}" in
  deploy)
    [[ "${arg:-}" =~ ^[0-9a-f]{40}$ ]] || die "usage: deploy <40-hex commit sha>"
    rel="$LAB_HOME/releases/$arg"
    rm -rf "$rel.partial" && mkdir -p "$rel.partial"
    trap 'rm -rf "$rel.partial"' EXIT # gone after a refused or broken upload
    # At most 100 MB; GNU tar drops absolute paths and refuses members that escape with '..'.
    head -c 100000000 | tar -xz --no-same-owner -C "$rel.partial"
    [[ -x "$rel.partial/deploy/deploy.sh" ]] || die "tarball has no deploy/deploy.sh"
    rm -rf "$rel" && mv "$rel.partial" "$rel"
    trap - EXIT
    exec "$rel/deploy/deploy.sh" "$arg"
    ;;
  inspect)
    [[ " $NAMESPACES " == *" ${arg:-} "* ]] || die "usage: inspect <one of: $NAMESPACES>"
    export KUBECONFIG="$LAB_HOME/.kube/inspector"
    echo "== pods ($arg)"; kubectl -n "$arg" get pods -o wide
    echo; echo "== warning events ($arg)"
    kubectl -n "$arg" get events --field-selector type=Warning --sort-by=.lastTimestamp | tail -30
    kubectl -n "$arg" get pods --no-headers |
      awk '{split($2, r, "/")} $3 == "Completed" {next} $3 != "Running" || r[1] != r[2] {print $1}' | head -5 |
      while read -r pod; do
        echo; echo "== describe $pod"; kubectl -n "$arg" describe pod "$pod" | sed -n '/^Containers:/,$p' | head -80
        echo; echo "== logs $pod (last 60 lines per container)"
        kubectl -n "$arg" logs "$pod" --all-containers --tail=60 2>&1 || true
        kubectl -n "$arg" logs "$pod" --all-containers --tail=30 --previous 2>/dev/null | sed 's/^/[previous] /' || true
      done
    echo; echo "== resource usage ($arg)"; kubectl -n "$arg" top pods 2>/dev/null || echo "(metrics not available)"
    ;;
  status)
    export KUBECONFIG="$LAB_HOME/.kube/inspector"
    echo "current release: $(basename "$(readlink -f "$LAB_HOME/current" 2>/dev/null || echo none)")"
    kubectl get nodes -o wide
    echo; kubectl top nodes 2>/dev/null || true
    echo; kubectl get pods -A --no-headers | awk '{n[$1]++; if ($4 != "Running" && $4 != "Completed") bad[$1]++}
      END {for (k in n) printf "%-15s %3d pods, %d not running\n", k, n[k], bad[k]}' | sort
    ;;
  *) die "allowed commands: 'deploy <sha>', 'inspect <namespace>', 'status'" ;;
esac
