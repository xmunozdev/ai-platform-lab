#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret atlassian-mcp exists there with key authorization holding a
# "Basic …" value (#114 AC4), and Secret lab-gateway-exchange with a non-empty key client-secret
# (the contoso-hr token exchange). Prints names only, never values. Created by the owner (#111, #182).
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the value never leaves the API server response.
# "QmFzaWMg" is base64 of "Basic ".
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret atlassian-mcp \
  -o go-template='{{with index .data "authorization"}}{{if eq (printf "%.8s" .) "QmFzaWMg"}}yes{{end}}{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret atlassian-mcp is missing in namespace $ns, or its key authorization doesn't hold a 'Basic …' value." >&2
  echo "Create it on the VM as in issue #111 step 5 (see platform/rovo-mcp/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret lab-gateway-exchange \
  -o go-template='{{if index .data "client-secret"}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret lab-gateway-exchange is missing in namespace $ns, or its key client-secret is empty." >&2
  echo "Create it on the VM as in issue #182 step 1 (see platform/rovo-mcp/README.md, Owner config). Values never go in Git." >&2
  exit 1
fi
echo "Secrets atlassian-mcp (key authorization) and lab-gateway-exchange (key client-secret) present in $ns"
