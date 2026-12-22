#!/usr/bin/env bash
# e2e only: push the working tree as the OCI artifact `lab:e2e` to the k3d registry
# that scripts/e2e.sh starts. Prints the pushed manifest digest (sha256:…).
#   push.sh            the tree as it is (git-tracked + untracked, not ignored)
#   push.sh --no-fixture   same, but platform/delivery/flux/e2e/fixture/ emptied (`resources: []`), to prove
#                      prune. Emptied, not removed: a missing path makes the Kustomization fail
#                      ("path not found") and prune nothing.
# Env: E2E_REGISTRY (default 127.0.0.1:5055, the host side of k3d-lab-e2e-registry).
set -euo pipefail
cd "$(dirname "$0")/../../../.." || exit 1
reg="${E2E_REGISTRY:-127.0.0.1:5055}"
tree="$(mktemp -d)"; trap 'rm -rf "$tree"' EXIT
git ls-files -z -co --exclude-standard | while IFS= read -r -d '' f; do
  [[ -e "$f" ]] || continue # deleted but not staged
  mkdir -p "$tree/$(dirname "$f")" && cp -p "$f" "$tree/$f"
done
if [[ "${1:-}" == --no-fixture ]]; then
  rm -rf "$tree/platform/delivery/flux/e2e/fixture" && mkdir -p "$tree/platform/delivery/flux/e2e/fixture"
  printf 'apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources: []\n' \
    >"$tree/platform/delivery/flux/e2e/fixture/kustomization.yaml"
fi
# The registry is on loopback: never through an egress proxy.
NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1,localhost${no_proxy:+,$no_proxy}" \
  flux push artifact "oci://$reg/lab:e2e" --path "$tree" --insecure-registry --source local \
  --revision "e2e@sha1:$(git rev-parse HEAD)" -o json |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["digest"])'
