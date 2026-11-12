#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret oauth2-proxy exists there with non-empty keys client-secret
# and cookie-secret (#82 AC1). Prints names only, never values. Created by the owner (#78).
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the values never leave the API server response.
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret oauth2-proxy \
  -o go-template='{{if and (index .data "client-secret") (index .data "cookie-secret")}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret oauth2-proxy is missing in namespace $ns, or lacks non-empty keys client-secret and cookie-secret." >&2
  echo "Create it on the VM as in issue #78 (see platform/oauth2-proxy/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secret oauth2-proxy present in $ns (keys client-secret, cookie-secret)"
