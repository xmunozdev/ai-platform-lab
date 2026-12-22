#!/usr/bin/env bash
# kagent (controller + bundled Postgres) in agents. Flux applies it: flux/ holds a Kustomization
# (dependsOn = deps, wait: true) whose path release/ has manifests/ and the HelmRelease. This
# script applies those Flux objects (the e2e overlay on k3d) and waits until they are Ready at the
# current revision. On the VM, lab-root applies them and install.sh doesn't run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../../scripts/lib/flux.sh
flux_installed || { echo "kagent: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the fake chat key stands in for the owner's step; the test Agent and the smoke policies.
# The key is shared with platform/experience/open-webui/e2e (same value): created only if missing, never
# server-side applied, so neither component's apply conflicts on the write-only stringData.
if [[ "$LAB_ENV" == e2e ]]; then
  k -n agents get secret lab-gateway-chat-key >/dev/null 2>&1 ||
    k -n agents create secret generic lab-gateway-chat-key --from-literal=key=fake-chat-key-e2e >/dev/null
  k apply --server-side --field-manager=lab-kagent -k e2e/ >/dev/null
fi
# The default ModelConfig names the owner's Secret; fail here first with the message.
./check-secret.sh agents
flux_apply platform/agent-runtime/kagent
