#!/usr/bin/env bash
# Writes the lab's k3s config file (ADR 0012, #51) and prints `changed` or `unchanged`, so
# bootstrap-vm.sh restarts k3s only when it changed. A different existing file is kept as
# <file>.bak.<UTC timestamp>. scripts/e2e.sh passes the same kube-proxy arg to k3d
# (scripts/tests/run.sh checks they match).
#   k3s-config.sh [file]   default /etc/rancher/k3s/config.yaml
set -euo pipefail
file="${1:-/etc/rancher/k3s/config.yaml}"
want="# Managed by deploy/bootstrap-vm.sh; edits are overwritten (a backup is kept).
# NodePorts answer on loopback only: the laptop reaches them with ssh -L, never on the public
# IP (kube-proxy rewrites NodePort traffic before ufw sees it, ADR 0012).
kube-proxy-arg:
  - nodeport-addresses=127.0.0.1/32"
if [[ -f "$file" && "$(cat "$file")" == "$want" ]]; then echo unchanged; exit 0; fi
[[ -s "$file" ]] && cp -p "$file" "$file.bak.$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$(dirname "$file")"
printf '%s\n' "$want" >"$file.tmp"
chmod 600 "$file.tmp"
mv "$file.tmp" "$file"
echo changed
