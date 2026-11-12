#!/usr/bin/env bash
# Atlassian Rovo MCP behind lab-gateway at /mcp (#114, ADR 0019): an MCP backend + HTTPRoute on
# the existing proxy. No pods of its own on the VM.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# The read-only tool allowlist (#115): stop before changing anything if it lists a write tool.
./check-allowlist.sh
NAMESPACE=platform
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-rovo-mcp -k "$1"; }
# e2e: the fake Secret and the Rovo stand-in first; the backend then comes from e2e/overlay,
# which is manifests/ with the target pointed at the stand-in.
manifests=manifests
if [[ "$LAB_ENV" == e2e ]]; then
  apply e2e/
  k -n "$NAMESPACE" rollout status deployment/rovo-mcp-mock --timeout=120s
  manifests=e2e/overlay
fi
# The Secret is the owner's (#111): stop before changing anything if it is missing (AC4).
./check-secret.sh "$NAMESPACE"
apply "$manifests"
k -n "$NAMESPACE" wait agentgatewaybackend/lab-mcp --for=condition=Accepted --timeout=120s >/dev/null
k -n "$NAMESPACE" wait httproute/rovo-mcp --timeout=120s \
  --for=jsonpath='{.status.parents[0].conditions[?(@.type=="ResolvedRefs")].status}'=True >/dev/null
k -n "$NAMESPACE" wait agentgatewaypolicy/rovo-mcp-read-tools --timeout=120s \
  --for=jsonpath='{.status.ancestors[0].conditions[?(@.type=="Attached")].status}'=True >/dev/null
