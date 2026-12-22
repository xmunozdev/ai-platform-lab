#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret penpot-token exists there with a non-empty key token, and
# ConfigMap flux-system/lab-settings has key PENPOT_TEAM_ID. Prints names only, never values.
# Both are the owner's.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# The template prints "yes" or nothing: the value never leaves the API server response.
has="$(k -n "$ns" get secret penpot-token -o go-template='{{if index .data "token"}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret penpot-token is missing in namespace $ns, or its key token is empty." >&2
  echo "Create it on the VM (see tenants/contoso/tools/penpot-mcp/README.md, Owner config). Values never go in Git." >&2
  exit 1
fi
team="$(k -n flux-system get configmap lab-settings -o jsonpath='{.data.PENPOT_TEAM_ID}' 2>/dev/null || true)"
if [[ -z "$team" ]]; then
  echo "ERROR: ConfigMap lab-settings in flux-system is missing, or has no key PENPOT_TEAM_ID." >&2
  echo "Add it on the VM (see tenants/contoso/tools/penpot-mcp/README.md, Owner config)." >&2
  exit 1
fi
echo "Secret penpot-token (key token) present in $ns; PENPOT_TEAM_ID set"
