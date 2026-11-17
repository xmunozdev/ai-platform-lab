#!/usr/bin/env bash
# Fails unless every node's k3s runs kube-proxy with nodeport-addresses=127.0.0.1/32 (#51, ADR
# 0012). Without it, NodePort lab-gateway-nodeport would answer on the VM's public IP, and ufw
# can't stop that. install.sh runs it in e2e and smoke after it; on the VM, bootstrap-vm.sh's
# k3s-config.sh sets the arg (Flux applies the NodePort whatever the node args, #139). Reads the k3s.io/node-args
# annotation (k3s records CLI and config.yaml args there at start).
# Tests: NODE_ARGS="<node> <json args>" lines replace the cluster lookup.
set -euo pipefail
: "${KUBE_CONTEXT:=}"
want=nodeport-addresses=127.0.0.1/32
rows="${NODE_ARGS-$(kubectl --context "$KUBE_CONTEXT" get nodes \
  -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.annotations.k3s\.io/node-args}{"\n"}{end}')}"
[[ -n "$rows" ]] || { echo "check-nodeports: no nodes found" >&2; exit 1; }
bad=()
while read -r node args; do
  [[ -z "$node" ]] && continue
  python3 -c 'import json, sys
a = json.loads(sys.argv[1] or "[]")
pairs = zip(a, a[1:] + [""])
ok = any(x == "--kube-proxy-arg=" + sys.argv[2] or (x == "--kube-proxy-arg" and y == sys.argv[2]) for x, y in pairs)
sys.exit(0 if ok else 1)' "$args" "$want" 2>/dev/null || bad+=("$node")
done <<<"$rows"
if ((${#bad[@]})); then
  echo "check-nodeports: k3s on ${bad[*]} lacks kube-proxy $want, so NodePorts would be public." >&2
  echo "Re-run deploy/bootstrap-vm.sh on the VM first (#52, deploy/README.md)." >&2
  exit 1
fi
echo "check-nodeports: every node binds NodePorts to 127.0.0.1 only"
