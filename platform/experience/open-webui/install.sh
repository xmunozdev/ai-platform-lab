#!/usr/bin/env bash
# Open WebUI (hosted chat) + SearXNG (its web search) in agents (ADR 0018).
# Flux applies it: flux/ holds a Kustomization (dependsOn = deps, wait for both Deployments)
# whose path is manifests/. This script applies those Flux objects (the e2e overlay on k3d) and
# waits until they are Ready at the current revision. On the VM, lab-root applies them and
# install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
NS=agents
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../../scripts/lib/flux.sh
flux_installed || { echo "open-webui: Flux applies it: install platform/delivery/flux first" >&2; exit 1; }
# e2e: the fake open-webui Secret and the smoke helper policies stand in for the owner's step.
if [[ "$LAB_ENV" == e2e ]]; then k apply --server-side --field-manager=lab-open-webui -k e2e/ >/dev/null; fi
# The Secret is the owner's. Flux applies regardless (on the VM its consumer then
# never gets Ready); fail here first with the message.
./check-secret.sh "$NS"
flux_apply platform/experience/open-webui
