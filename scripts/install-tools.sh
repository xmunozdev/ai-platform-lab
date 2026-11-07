#!/usr/bin/env bash
# Installs the pinned CLIs the throwaway cluster needs (ADR 0009): kubectl, helm, k3d.
# Idempotent; verifies SHA-256 against values pinned here. Linux amd64 only.
# Versions must match docs/architecture.md -> Versions.
set -euo pipefail

KUBECTL_VERSION=v1.36.6
KUBECTL_SHA256=29818b6729dc9262b692307470d0558d027725e738be5dd47c760261868a2634
HELM_VERSION=v4.3.1
HELM_SHA256=0403a88ae20913d11b10a2467b50087721fea7581736da6b9d3992f5357fe54b
K3D_VERSION=v5.8.3
K3D_SHA256=dbaa79a76ace7f4ca230a1ff41dc7d8a5036a8ad0309e9c54f9bf3836dbe853e

BIN_DIR="${BIN_DIR:-$([[ $(id -u) == 0 ]] && echo /usr/local/bin || echo "$HOME/.local/bin")}"
mkdir -p "$BIN_DIR"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

fetch() { # url sha256 dest
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet - || { echo "checksum mismatch: $1" >&2; exit 1; }
}
have() { # expected-version cmd args...
  local want="$1"; shift
  command -v "$1" >/dev/null && "$@" 2>/dev/null | grep -qF "$want"
}

if ! have "$KUBECTL_VERSION" kubectl version --client; then
  fetch "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl" "$KUBECTL_SHA256" "$tmp/kubectl"
  install -m 755 "$tmp/kubectl" "$BIN_DIR/kubectl"
fi
if ! have "$HELM_VERSION" helm version --short; then
  fetch "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" "$HELM_SHA256" "$tmp/helm.tgz"
  tar -xzf "$tmp/helm.tgz" -C "$tmp" && install -m 755 "$tmp/linux-amd64/helm" "$BIN_DIR/helm"
fi
if ! have "$K3D_VERSION" k3d version; then
  fetch "https://github.com/k3d-io/k3d/releases/download/$K3D_VERSION/k3d-linux-amd64" "$K3D_SHA256" "$tmp/k3d"
  install -m 755 "$tmp/k3d" "$BIN_DIR/k3d"
fi

# Cloud sessions ship the Docker CLI without a running daemon: start it.
if command -v dockerd >/dev/null && ! docker info >/dev/null 2>&1 && [[ $(id -u) == 0 ]]; then
  nohup dockerd >/var/log/dockerd.log 2>&1 &
  for _ in $(seq 1 20); do docker info >/dev/null 2>&1 && break; sleep 1; done
fi

echo "tools: kubectl $KUBECTL_VERSION, helm $HELM_VERSION, k3d $K3D_VERSION in $BIN_DIR"
