#!/usr/bin/env bash
# One-time (idempotent) VM setup for the AI Platform Lab (ADRs 0008, 0010). Run as root on the
# VM. First time, from a copy of the repo's deploy/ folder:
#
#   scp -r deploy root@<VM_IP>:/root/lab-deploy
#   ssh root@<VM_IP> 'bash /root/lab-deploy/bootstrap-vm.sh'      [--rotate-key] [--no-firewall]
#
# Re-runs, from the last good deploy (deploy/README.md):
#   bash /srv/ai-platform-lab/current/deploy/bootstrap-vm.sh
# What it does:
#   1. k3s (pinned, Traefik disabled, secrets encrypted at rest, NodePorts on loopback only)
#   2. firewall (firewall.sh, fails closed): only SSH from outside; the k3s API (6443) and kubelet
#      are NOT reachable from the internet. Pods/services keep working. fail2ban for SSH.
#      80/443 are public through ServiceLB (public-gateway, ADR 0016), not through ufw.
#   3. ServiceAccounts + kubeconfigs: lab-deployer (deploys), lab-inspector (read-only) and
#      lab-smoke (the verify agent; its rights are in infra/k3s, applied by Flux)
#   4. user `labdeploy` whose SSH key can only run the root-owned ssh-entry (deploy/inspect/status)
#   5. user `labverify` + lab-verify.timer: the verify agent (verify.sh, #142), outbound only; it
#      reads its GitHub token from /etc/ai-platform-lab/verify-token (root:labverify 0640, owner step)
#   6. prints the GitHub secrets to paste
set -euo pipefail

K3S_VERSION="v1.36.5+k3s1" # keep in sync with scripts/e2e.sh and docs/architecture.md §9
K3S_INSTALL_SHA256=46177d4c99440b4c0311b67233823a8e8a2fc09693f6c89af1a7161e152fbfad # install.sh at that tag
K3S_BIN_SHA256=d73847bcd3c5fccef0115b372e2f9a91f3032dc84bbf71518a4617565294d313     # k3s (amd64) of that release
LAB_HOME=/srv/ai-platform-lab
LAB_USER=labdeploy
VERIFY_USER=labverify
VERIFY_HOME=/var/lib/lab-verify
VERIFY_TOKEN=/etc/ai-platform-lab/verify-token
ENTRY=/usr/local/lib/ai-platform-lab/ssh-entry
POD_CIDR=10.42.0.0/16
SVC_CIDR=10.43.0.0/16
ROTATE_KEY=false
FIREWALL=true
HERE="$(cd "$(dirname "$0")" && pwd)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rotate-key) ROTATE_KEY=true; shift ;;
    --no-firewall) FIREWALL=false; shift ;;
    -h | --help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

c_ok() { printf '\033[32m✔\033[0m %s\n' "$*"; }
c_info() { printf '\033[36m•\033[0m %s\n' "$*"; }
c_warn() { printf '\033[33m!\033[0m %s\n' "$*"; }
die() { printf '\033[31m✘ %s\033[0m\n' "$*" >&2; exit 1; }
# After k3s (re)starts, wait until the API answers, the node is Ready and kube-proxy has written
# its iptables chains, so ufw doesn't reload in the middle of k3s rewriting iptables (#59).
k3s_settle() {
  for _ in $(seq 1 60); do k3s kubectl get --raw /readyz >/dev/null 2>&1 && break; sleep 2; done
  k3s kubectl wait --for=condition=Ready node --all --timeout=120s >/dev/null ||
    die "k3s started but the node is not Ready; check 'journalctl -u k3s -n 50'."
  for _ in $(seq 1 30); do iptables-save -t nat 2>/dev/null | grep -q '^:KUBE-SERVICES' && break; sleep 2; done
  sleep 5
}

[[ $EUID -eq 0 ]] || die "Run as root."
[[ "$(uname -m)" == x86_64 ]] || die "Pinned binaries are x86_64; this VM is $(uname -m)."
command -v systemctl >/dev/null || die "systemd is required."
command -v apt-get >/dev/null || die "This script supports Debian/Ubuntu (apt)."
for f in ssh-entry.sh k3s-config.sh firewall.sh verify.sh lab-verify.service lab-verify.timer; do
  [[ -f "$HERE/$f" ]] || die "Copy the whole deploy/ folder: $HERE/$f is missing."
done
# shellcheck disable=SC1091
. /etc/os-release
c_info "OS: $PRETTY_NAME, $(nproc) vCPU, $(free -g | awk '/^Mem:/{print $2}') GB RAM"

need=()
for pkg in curl ca-certificates tar gzip openssh-server python3; do dpkg -s "$pkg" >/dev/null 2>&1 || need+=("$pkg"); done
$FIREWALL && for pkg in ufw fail2ban; do dpkg -s "$pkg" >/dev/null 2>&1 || need+=("$pkg"); done
if ((${#need[@]})); then
  c_info "Installing: ${need[*]}"
  apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need[@]}" >/dev/null
fi

# ---------------------------------------------------------------- 1. k3s
# The config file is written first, so a fresh install starts with it (the installer (re)starts
# k3s); an existing k3s at the pinned version is restarted only when the file changed.
k3s_config=unchanged
if [[ -z "${BOOTSTRAP_SKIP_K3S:-}" ]]; then
  k3s_config="$(bash "$HERE/k3s-config.sh" /etc/rancher/k3s/config.yaml)"
  if [[ "$k3s_config" == changed ]]; then c_info "k3s config /etc/rancher/k3s/config.yaml changed (NodePorts on 127.0.0.1 only)"
  else c_ok "k3s config /etc/rancher/k3s/config.yaml up to date"; fi
  if compgen -G "/etc/rancher/k3s/config.yaml.bak.*" >/dev/null; then
    c_warn "An earlier k3s config is kept as /etc/rancher/k3s/config.yaml.bak.*; move keys you still need into deploy/k3s-config.sh"
  fi
fi
if [[ -n "${BOOTSTRAP_SKIP_K3S:-}" ]]; then
  c_warn "BOOTSTRAP_SKIP_K3S set: skipping k3s and Kubernetes setup (tests only)"
elif command -v k3s >/dev/null && k3s --version | grep -qF "$K3S_VERSION"; then
  c_ok "k3s $K3S_VERSION already installed"
  if [[ "$k3s_config" == changed ]] && systemctl is-active --quiet k3s; then
    c_info "Restarting k3s to apply the config (pods keep running; the API is back in ~30 s)"
    systemctl restart k3s || die "k3s did not restart; check 'journalctl -u k3s -n 50'."
    k3s_settle
    c_ok "k3s restarted"
  elif [[ "$k3s_config" == changed ]]; then
    c_warn "k3s is not running; it picks up the new config when it starts"
  fi
else
  c_info "Installing k3s $K3S_VERSION"
  tmp="$(mktemp -d)"
  # We download and verify both files ourselves, with patient retries: GitHub release downloads
  # can answer 504 for minutes, and pinned checksums don't depend on GitHub's checksum file.
  retry=(--retry 10 --retry-delay 5 --retry-max-time 300 --retry-all-errors)
  tag="${K3S_VERSION/+/%2B}"
  curl -fsSL "${retry[@]}" -o "$tmp/install.sh" "https://raw.githubusercontent.com/k3s-io/k3s/$tag/install.sh" ||
    die "Could not download k3s install.sh (GitHub down?). Re-run later; it's safe."
  echo "$K3S_INSTALL_SHA256  $tmp/install.sh" | sha256sum -c --quiet - || die "k3s install.sh checksum mismatch."
  c_info "Downloading the k3s binary (retries for up to ~5 minutes if GitHub is flaky)"
  curl -fL --progress-bar "${retry[@]}" -o "$tmp/k3s" "https://github.com/k3s-io/k3s/releases/download/$tag/k3s" ||
    die "Could not download the k3s binary (GitHub down?). Re-run later; it's safe."
  echo "$K3S_BIN_SHA256  $tmp/k3s" | sha256sum -c --quiet - || die "k3s binary checksum mismatch."
  install -m 755 "$tmp/k3s" /usr/local/bin/k3s
  c_ok "k3s binary verified (sha256 ${K3S_BIN_SHA256:0:12}…)"
  INSTALL_K3S_SKIP_DOWNLOAD=true INSTALL_K3S_VERSION="$K3S_VERSION" \
    INSTALL_K3S_EXEC="server --disable=traefik --write-kubeconfig-mode=600 --secrets-encryption" \
    sh "$tmp/install.sh" 2>&1 | sed 's/^/    /'
  [[ "${PIPESTATUS[0]}" == 0 ]] || die "k3s installer failed (output above)."
  rm -rf "$tmp"
  k3s_settle
  c_ok "k3s $(k3s --version | head -1 | awk '{print $3}') installed"
fi

# ---------------------------------------------------------------- 2. firewall
SSH_PORT="$(sshd -T 2>/dev/null | awk '/^port /{print $2; exit}' || true)"
SSH_PORT="${SSH_PORT:-22}"
if $FIREWALL; then
  bash "$HERE/firewall.sh" "$SSH_PORT" "$POD_CIDR" "$SVC_CIDR" >/dev/null ||
    die "Firewall step failed (message above). Fix it and re-run; the script stops here on purpose."
  systemctl enable --now fail2ban >/dev/null 2>&1 || c_warn "fail2ban did not start; check 'systemctl status fail2ban'"
  c_ok "Firewall: active, inbound only SSH ($SSH_PORT/tcp) + pod/service networks; fail2ban on"
else
  c_warn "--no-firewall: make sure 6443 (k3s API) and 10250 (kubelet) are NOT reachable from the internet"
fi
[[ "$(sshd -T 2>/dev/null | awk '/^passwordauthentication /{print $2}')" == no ]] ||
  c_warn "sshd allows password logins. Recommended: 'PasswordAuthentication no', then reload ssh."

# ---------------------------------------------------------------- 3. Kubernetes identities
if [[ -z "${BOOTSTRAP_SKIP_K3S:-}" ]]; then
  export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
  for _ in $(seq 1 60); do kubectl get --raw /readyz >/dev/null 2>&1 && break; sleep 2; done
  kubectl wait --for=condition=Ready node --all --timeout=120s >/dev/null
  kubectl apply -f - >/dev/null <<'EOF'
apiVersion: v1
kind: ServiceAccount
metadata: {name: lab-deployer, namespace: kube-system}
---
apiVersion: v1
kind: ServiceAccount
metadata: {name: lab-inspector, namespace: kube-system}
---
# The verify agent's identity (#142): every right it has is in infra/k3s/manifests/lab-smoke.yaml.
apiVersion: v1
kind: ServiceAccount
metadata: {name: lab-smoke, namespace: kube-system}
---
apiVersion: v1
kind: Secret
type: kubernetes.io/service-account-token
metadata: {name: lab-smoke-token, namespace: kube-system, annotations: {kubernetes.io/service-account.name: lab-smoke}}
---
apiVersion: v1
kind: Secret
type: kubernetes.io/service-account-token
metadata: {name: lab-deployer-token, namespace: kube-system, annotations: {kubernetes.io/service-account.name: lab-deployer}}
---
apiVersion: v1
kind: Secret
type: kubernetes.io/service-account-token
metadata: {name: lab-inspector-token, namespace: kube-system, annotations: {kubernetes.io/service-account.name: lab-inspector}}
---
# Charts bring CRDs and ClusterRoles, so the deployer needs cluster-wide rights (ADR 0010).
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: {name: lab-deployer}
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: cluster-admin}
subjects: [{kind: ServiceAccount, name: lab-deployer, namespace: kube-system}]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {name: lab-inspector}
rules:
  - {apiGroups: [""], resources: [nodes], verbs: [get, list]}
  - {apiGroups: [metrics.k8s.io], resources: [pods, nodes], verbs: [get, list]}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: {name: lab-inspector-view}
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: view}
subjects: [{kind: ServiceAccount, name: lab-inspector, namespace: kube-system}]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: {name: lab-inspector}
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: lab-inspector}
subjects: [{kind: ServiceAccount, name: lab-inspector, namespace: kube-system}]
EOF
  c_ok "ServiceAccounts lab-deployer (cluster-admin), lab-inspector (view, no Secrets), lab-smoke (probes, no Secrets)"
fi

# ---------------------------------------------------------------- 4. deploy user + entry point
id "$LAB_USER" >/dev/null 2>&1 || { useradd --system --create-home --home-dir "$LAB_HOME" --shell /bin/bash "$LAB_USER"; c_ok "Created user $LAB_USER"; }
usermod -p '*' "$LAB_USER" # no password, but key auth works
install -d -o "$LAB_USER" -g "$LAB_USER" -m 755 "$LAB_HOME" "$LAB_HOME/releases" "$LAB_HOME/bin"
install -d -o "$LAB_USER" -g "$LAB_USER" -m 700 "$LAB_HOME/.kube" "$LAB_HOME/.ssh"
install -d -o root -g root -m 755 "$(dirname "$ENTRY")"
install -o root -g root -m 755 "$HERE/ssh-entry.sh" "$ENTRY"
c_ok "Entry point $ENTRY (root-owned)"


AUTH="$LAB_HOME/.ssh/authorized_keys"
KEY_TMP=""
if $ROTATE_KEY || ! grep -q "ai-platform-lab-deploy" "$AUTH" 2>/dev/null; then
  KEY_TMP="$(mktemp -d)"
  ssh-keygen -q -t ed25519 -N '' -C ai-platform-lab-deploy -f "$KEY_TMP/key"
  touch "$AUTH" && sed -i '/ai-platform-lab-deploy/d' "$AUTH"
  echo "restrict,command=\"$ENTRY\" $(cat "$KEY_TMP/key.pub")" >>"$AUTH"
  chown "$LAB_USER:$LAB_USER" "$AUTH" && chmod 600 "$AUTH"
  c_ok "Deploy key generated; it can only run $ENTRY"
else
  c_ok "Deploy key already authorized (use --rotate-key for a new one)"
fi
if allow="$(sshd -T 2>/dev/null | awk '/^allowusers /{$1=""; print}')" && [[ -n "${allow// /}" && " $allow " != *" $LAB_USER "* ]]; then
  c_warn "sshd has 'AllowUsers$allow'. Add $LAB_USER there and reload ssh, or deploys can't log in."
fi

# ---------------------------------------------------------------- 5. verify agent (#142)
id "$VERIFY_USER" >/dev/null 2>&1 || { useradd --system --create-home --home-dir "$VERIFY_HOME" --shell /usr/sbin/nologin "$VERIFY_USER"; c_ok "Created user $VERIFY_USER"; }
install -d -o "$VERIFY_USER" -g "$VERIFY_USER" -m 700 "$VERIFY_HOME" "$VERIFY_HOME/.kube" "$VERIFY_HOME/bin"
install -d -o root -g "$VERIFY_USER" -m 750 "$(dirname "$VERIFY_TOKEN")"
install -o root -g root -m 755 "$HERE/verify.sh" "$(dirname "$ENTRY")/verify"
# deploy.sh (labdeploy) and verify.sh (labverify) flock it read-only: one smoke run at a time.
[[ -f /var/lib/ai-platform-lab-smoke.lock ]] || install -o root -g root -m 644 /dev/null /var/lib/ai-platform-lab-smoke.lock

if [[ -z "${BOOTSTRAP_SKIP_K3S:-}" ]]; then
  ca="$(base64 -w0 /var/lib/rancher/k3s/server/tls/server-ca.crt)"
  # kubeconfig <who> <file> <owner>: ServiceAccount lab-<who>'s token, for the local API only.
  kubeconfig() {
    local token=""
    for _ in $(seq 1 30); do
      token="$(kubectl -n kube-system get secret "lab-$1-token" -o jsonpath='{.data.token}' 2>/dev/null | base64 -d)"
      [[ -n "$token" ]] && break; sleep 1
    done
    [[ -n "$token" ]] || die "token for lab-$1 was not issued"
    umask 077
    cat >"$2" <<EOF
apiVersion: v1
kind: Config
clusters: [{name: lab, cluster: {server: "https://127.0.0.1:6443", certificate-authority-data: "$ca"}}]
users: [{name: lab-$1, user: {token: "$token"}}]
contexts: [{name: lab, context: {cluster: lab, user: lab-$1}}]
current-context: lab
EOF
    umask 022
    chown "$3:$3" "$2" && chmod 600 "$2"
  }
  kubeconfig deployer "$LAB_HOME/.kube/deployer" "$LAB_USER"
  kubeconfig inspector "$LAB_HOME/.kube/inspector" "$LAB_USER"
  kubeconfig smoke "$VERIFY_HOME/.kube/smoke" "$VERIFY_USER"
  kubeconfig inspector "$VERIFY_HOME/.kube/inspector" "$VERIFY_USER"
  c_ok "Kubeconfigs in $LAB_HOME/.kube (deployer, inspector) and $VERIFY_HOME/.kube (smoke, inspector)"
fi

if [[ -f "$VERIFY_TOKEN" ]]; then
  chown root:"$VERIFY_USER" "$VERIFY_TOKEN" && chmod 640 "$VERIFY_TOKEN"
  c_ok "GitHub token for the verify agent: $VERIFY_TOKEN (root:$VERIFY_USER 0640)"
else
  c_warn "No $VERIFY_TOKEN yet: lab-verify logs 'token file missing' until the owner adds it (deploy/README.md)"
fi
install -o root -g root -m 644 "$HERE/lab-verify.service" "$HERE/lab-verify.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now lab-verify.timer >/dev/null 2>&1 || c_warn "lab-verify.timer did not start; check 'systemctl status lab-verify.timer'"
c_ok "Verify agent: lab-verify.timer every minute as $VERIFY_USER (journalctl -u lab-verify)"

# ---------------------------------------------------------------- 6. summary
PUBLIC_IP="$(curl -fsS4 --max-time 5 https://api.ipify.org 2>/dev/null ||
  ip -4 route get 1.1.1.1 | awk '{for (i = 1; i <= NF; i++) if ($i == "src") print $(i + 1)}')"
if [[ "$SSH_PORT" == 22 ]]; then host_tag="$PUBLIC_IP"; else host_tag="[$PUBLIC_IP]:$SSH_PORT"; fi
KNOWN_HOSTS="$(for f in /etc/ssh/ssh_host_*_key.pub; do echo "$host_tag $(cut -d' ' -f1,2 "$f")"; done)"

cat <<EOF

────────────────────────────────────────────────────────────────────────
 Done. Add these in GitHub → repo Settings → Environments → "vm" (create it)
────────────────────────────────────────────────────────────────────────
 Secret   DEPLOY_HOST          $PUBLIC_IP
EOF
[[ "$SSH_PORT" != 22 ]] && echo " Secret   DEPLOY_SSH_PORT      $SSH_PORT"
cat <<EOF

 Secret   DEPLOY_KNOWN_HOSTS   (all lines between the markers)
-----BEGIN KNOWN HOSTS-----
$KNOWN_HOSTS
-----END KNOWN HOSTS-----
EOF
if [[ -n "$KEY_TMP" ]]; then
  echo
  echo " Secret   DEPLOY_SSH_KEY       (everything from BEGIN to END, inclusive)"
  cat "$KEY_TMP/key"
  shred -u "$KEY_TMP/key" 2>/dev/null || rm -f "$KEY_TMP/key"
  rm -rf "$KEY_TMP"
  echo
  c_warn "The private key above is not stored on this server. Lost it? Re-run with --rotate-key."
fi
cat <<EOF

 Then: GitHub → Actions → Deploy → Run workflow. It should end with "deployed <sha>" and
 "k3s API not reachable from the internet".
 Your admin kubeconfig stays on the VM (/etc/rancher/k3s/k3s.yaml); reach it via the SSH tunnel.
EOF
