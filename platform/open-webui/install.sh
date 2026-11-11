#!/usr/bin/env bash
# Open WebUI (hosted chat) + SearXNG (its web search) in agents (#88, ADR 0018).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
NS=agents
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-open-webui -k "$1"; }
# e2e: the fake open-webui Secret and the smoke helper policies stand in for the owner's step.
if [[ "$LAB_ENV" == e2e ]]; then apply e2e/; fi
# The Secret is the owner's (#87): stop before changing anything if it is missing.
./check-secret.sh "$NS"
# NetworkPolicies come in the same apply, so the pods start inside them.
apply manifests
k -n "$NS" rollout status deployment/searxng --timeout=180s
k -n "$NS" rollout status deployment/open-webui --timeout=300s
