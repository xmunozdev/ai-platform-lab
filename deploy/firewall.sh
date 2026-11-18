#!/usr/bin/env bash
# ufw for the lab VM (ADR 0010, #59), run by bootstrap-vm.sh: inbound only SSH plus the k3s pod
# and service networks. Fails closed: it exits non-zero unless ufw ends active with default deny
# incoming. Each ufw call is retried, since ufw can fail while k3s rewrites iptables
# ("ERROR: Could not load logging rules"), which once left the VM's firewall off.
# 80/443 need no rule: k3s ServiceLB binds them for Service platform/public-gateway, and its
# iptables rules act before ufw's (ADR 0016, #80). Which Service is a LoadBalancer decides what is
# public; the Edge check workflow checks the result from the internet.
#   firewall.sh <ssh_port> <pod_cidr> <svc_cidr>      env: UFW_RETRY_DELAY (default 5 s)
set -uo pipefail
export LC_ALL=C # ufw's status output is parsed below
ssh_port="${1:?ssh port}" pod_cidr="${2:?pod cidr}" svc_cidr="${3:?service cidr}"
delay="${UFW_RETRY_DELAY:-5}"
failed=()
try() { # <label> <ufw args...>: up to 3 attempts
  local label="$1" i; shift
  for i in 1 2 3; do
    ufw "$@" >/dev/null && return 0
    ((i < 3)) && sleep "$delay"
  done
  failed+=("$label"); return 1
}
# Rules first: they are stored even while ufw is off. Without the SSH rule, enabling ufw could
# lock the owner out, so stop before enabling.
if try "allow ssh" allow "$ssh_port/tcp" comment ssh; then
  # k3s docs: with ufw, pods and services must be allowed in, or DNS and the API break inside.
  try "allow pods" allow from "$pod_cidr" comment k3s-pods
  try "allow services" allow from "$svc_cidr" comment k3s-services
  try "default deny incoming" default deny incoming
  try "default allow outgoing" default allow outgoing
  try "enable" --force enable
fi
status="$(ufw status verbose 2>&1)"
if ! grep -q '^Status: active' <<<"$status" || ! grep -q 'deny (incoming)' <<<"$status"; then
  echo "firewall NOT active (failed: ${failed[*]:-none}); 6443/10250 may be public. Run 'ufw --force enable' and check 'ufw status verbose'." >&2
  exit 1
fi
if ((${#failed[@]})); then
  echo "firewall active, but these steps failed: ${failed[*]}; check 'ufw status verbose'." >&2
  exit 1
fi
echo "firewall: active, default deny incoming; allowed: $ssh_port/tcp, $pod_cidr, $svc_cidr"
