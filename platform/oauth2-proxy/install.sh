#!/usr/bin/env bash
# oauth2-proxy in agents (#82, ADRs 0016, 0018): Keycloak login in front of Open WebUI, and
# public-gateway's route for code.lab.xmunoz.dev.
# Flux applies it (#141): flux/ holds a Kustomization (dependsOn = deps, wait for the Deployment and
# the route's ResolvedRefs) whose path is manifests/. This script applies those Flux objects (the
# e2e overlay on k3d) and waits until they are Ready at the current revision. On the VM, lab-root
# applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
NS=agents
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "oauth2-proxy: Flux applies it (#141): install platform/flux first" >&2; exit 1; }
# e2e: the fake oauth2-proxy Secret and the smoke helper policy stand in for the owner's step.
if [[ "$LAB_ENV" == e2e ]]; then k apply --server-side --field-manager=lab-oauth2-proxy -k e2e/ >/dev/null; fi
# The Secret is the owner's (#78). Flux applies regardless (smoke repeats this check, #141 AC4);
# fail here first with the message.
./check-secret.sh "$NS"
flux_apply platform/oauth2-proxy
