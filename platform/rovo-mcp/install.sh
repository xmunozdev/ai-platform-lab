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
# apply <dir> [-]: the kustomize dir, or with "-" its rendered manifests from stdin.
apply() { if [[ "${2:-}" == - ]]; then k apply --server-side --field-manager=lab-rovo-mcp -f -; else k apply --server-side --field-manager=lab-rovo-mcp -k "$1"; fi; }
PLACEHOLDER=00000000-0000-0000-0000-000000000000 # manifests/tenant-binding.yaml
# render <kustomize dir>: the component's manifests with the site's cloudId in place of the
# placeholder (#129). CLOUD_ID passed check-site.sh (a UUID), so it is safe in sed. Refuses a
# render without the placeholder (nothing to bind) or with it left over.
render() {
  local out
  out="$(k kustomize "$1")"
  grep -qF "$PLACEHOLDER" <<<"$out" || { echo "ERROR: $1 has no site placeholder to render" >&2; return 1; }
  out="${out//$PLACEHOLDER/$CLOUD_ID}"
  grep -qF "$PLACEHOLDER" <<<"$out" && { echo "ERROR: $1 still holds the site placeholder" >&2; return 1; }
  printf '%s\n' "$out"
}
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
# The site is the owner's too (#128, ADR 0020): stop before changing anything if it is missing.
CLOUD_ID="$(./check-site.sh "$NAMESPACE")"
rendered="$(render "$manifests")"
apply "$manifests" - <<<"$rendered"
k -n "$NAMESPACE" wait agentgatewaybackend/lab-mcp --for=condition=Accepted --timeout=120s >/dev/null
k -n "$NAMESPACE" wait httproute/rovo-mcp --timeout=120s \
  --for=jsonpath='{.status.parents[0].conditions[?(@.type=="ResolvedRefs")].status}'=True >/dev/null
for pol in rovo-mcp-read-tools rovo-mcp-tenant; do
  k -n "$NAMESPACE" wait "agentgatewaypolicy/$pol" --timeout=120s \
    --for=jsonpath='{.status.ancestors[0].conditions[?(@.type=="Attached")].status}'=True >/dev/null
done
