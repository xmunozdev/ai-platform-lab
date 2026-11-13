#!/usr/bin/env bash
# Installs the pinned CLIs for the throwaway cluster and the static checks (ADR 0009):
# kubectl, helm, k3d, kubeconform, gitleaks, shellcheck, flux (+ PyYAML for scripts/policy.py).
# Idempotent; verifies SHA-256 against values pinned here. Linux amd64 only.
# Versions must match docs/architecture.md -> Versions.
# INSTALL_ONLY="kubectl helm" limits it to some tools (the VM deploy uses that).
set -euo pipefail

KUBECTL_VERSION=v1.36.6
KUBECTL_SHA256=29818b6729dc9262b692307470d0558d027725e738be5dd47c760261868a2634
HELM_VERSION=v4.3.1
HELM_SHA256=0403a88ae20913d11b10a2467b50087721fea7581736da6b9d3992f5357fe54b
K3D_VERSION=v5.8.3
K3D_SHA256=dbaa79a76ace7f4ca230a1ff41dc7d8a5036a8ad0309e9c54f9bf3836dbe853e
KUBECONFORM_VERSION=v0.7.0
KUBECONFORM_SHA256=c31518ddd122663b3f3aa874cfe8178cb0988de944f29c74a0b9260920d115d3
GITLEAKS_VERSION=8.28.0
GITLEAKS_SHA256=a65b5253807a68ac0cafa4414031fd740aeb55f54fb7e55f386acb52e6a840eb
SHELLCHECK_VERSION=v0.11.0
SHELLCHECK_SHA256=8c3be12b05d5c177a04c29e3c78ce89ac86f1595681cab149b65b97c4e227198 # no upstream checksum file; pinned on first download
FLUX_VERSION=v2.10.0 # same as platform/flux/manifests/gotk-components.yaml
FLUX_SHA256=208dd7012c04fedeed5b2d0b6e63df3b15b1c34a381527811685c098bc9f8659
PYYAML_VERSION=6.0.3

BIN_DIR="${BIN_DIR:-$([[ $(id -u) == 0 ]] && echo /usr/local/bin || echo "$HOME/.local/bin")}"
mkdir -p "$BIN_DIR"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

# GitHub release downloads sometimes answer 504 for minutes: retry patiently (up to ~5 min).
CURL_RETRY=(--retry 10 --retry-delay 5 --retry-max-time 300 --retry-all-errors)
fetch() { # url sha256 dest
  curl -fsSL "${CURL_RETRY[@]}" -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet - || { echo "checksum mismatch: $1" >&2; exit 1; }
}
want_tool() { [[ -z "${INSTALL_ONLY:-}" || " $INSTALL_ONLY " == *" $1 "* ]]; }
have() { # expected-version cmd args...
  local want="$1"; shift
  command -v "$1" >/dev/null && "$@" 2>/dev/null | grep -qF "$want"
}

if want_tool kubectl && ! have "$KUBECTL_VERSION" kubectl version --client; then
  fetch "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl" "$KUBECTL_SHA256" "$tmp/kubectl"
  install -m 755 "$tmp/kubectl" "$BIN_DIR/kubectl"
fi
if want_tool helm && ! have "$HELM_VERSION" helm version --short; then
  fetch "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" "$HELM_SHA256" "$tmp/helm.tgz"
  tar -xzf "$tmp/helm.tgz" -C "$tmp" && install -m 755 "$tmp/linux-amd64/helm" "$BIN_DIR/helm"
fi
if want_tool k3d && ! have "$K3D_VERSION" k3d version; then
  fetch "https://github.com/k3d-io/k3d/releases/download/$K3D_VERSION/k3d-linux-amd64" "$K3D_SHA256" "$tmp/k3d"
  install -m 755 "$tmp/k3d" "$BIN_DIR/k3d"
fi
if want_tool kubeconform && ! have "${KUBECONFORM_VERSION#v}" kubeconform -v; then
  fetch "https://github.com/yannh/kubeconform/releases/download/$KUBECONFORM_VERSION/kubeconform-linux-amd64.tar.gz" "$KUBECONFORM_SHA256" "$tmp/kc.tgz"
  tar -xzf "$tmp/kc.tgz" -C "$tmp" kubeconform && install -m 755 "$tmp/kubeconform" "$BIN_DIR/kubeconform"
fi
if want_tool gitleaks && ! have "$GITLEAKS_VERSION" gitleaks version; then
  fetch "https://github.com/gitleaks/gitleaks/releases/download/v$GITLEAKS_VERSION/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" "$GITLEAKS_SHA256" "$tmp/gl.tgz"
  tar -xzf "$tmp/gl.tgz" -C "$tmp" gitleaks && install -m 755 "$tmp/gitleaks" "$BIN_DIR/gitleaks"
fi
if want_tool shellcheck && ! have "${SHELLCHECK_VERSION#v}" shellcheck --version; then
  fetch "https://github.com/koalaman/shellcheck/releases/download/$SHELLCHECK_VERSION/shellcheck-$SHELLCHECK_VERSION.linux.x86_64.tar.xz" "$SHELLCHECK_SHA256" "$tmp/sc.txz"
  tar -xJf "$tmp/sc.txz" -C "$tmp" && install -m 755 "$tmp/shellcheck-$SHELLCHECK_VERSION/shellcheck" "$BIN_DIR/shellcheck"
fi
if want_tool flux && ! have "${FLUX_VERSION#v}" flux --version; then
  fetch "https://github.com/fluxcd/flux2/releases/download/$FLUX_VERSION/flux_${FLUX_VERSION#v}_linux_amd64.tar.gz" "$FLUX_SHA256" "$tmp/flux.tgz"
  tar -xzf "$tmp/flux.tgz" -C "$tmp" flux && install -m 755 "$tmp/flux" "$BIN_DIR/flux"
fi
! want_tool pyyaml || python3 -c 'import yaml' 2>/dev/null || python3 -m pip install -q --user "PyYAML==$PYYAML_VERSION" 2>/dev/null ||
  python3 -m pip install -q --user --break-system-packages "PyYAML==$PYYAML_VERSION"

# Cloud sessions ship the Docker CLI without a running daemon: start it.
if want_tool docker && command -v dockerd >/dev/null && ! docker info >/dev/null 2>&1 && [[ $(id -u) == 0 ]]; then
  nohup dockerd >/var/log/dockerd.log 2>&1 &
  for _ in $(seq 1 20); do docker info >/dev/null 2>&1 && break; sleep 1; done
fi

[[ -n "${INSTALL_ONLY:-}" ]] && { echo "tools: $INSTALL_ONLY in $BIN_DIR"; exit 0; }
echo "tools: kubectl $KUBECTL_VERSION, helm $HELM_VERSION, k3d $K3D_VERSION, kubeconform $KUBECONFORM_VERSION, gitleaks $GITLEAKS_VERSION, shellcheck $SHELLCHECK_VERSION, flux $FLUX_VERSION in $BIN_DIR"
