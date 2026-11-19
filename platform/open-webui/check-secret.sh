#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret open-webui has a non-empty key secret-key (#88 AC1) and
# Secret lab-gateway-chat-key a non-empty key `key` (#22), Secret open-webui-oidc a non-empty key
# client-secret (#202). Prints names only, never values. Created by the owner (#87, #170, #203).
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
missing=()
# has <secret> <key>: the template prints "yes" or nothing, so the value never leaves the API server.
has() {
  [[ "$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret "$1" \
    -o go-template="{{if index .data \"$2\"}}yes{{end}}" 2>/dev/null || true)" == yes ]]
}
has open-webui secret-key || missing+=("open-webui (key secret-key)")
has lab-gateway-chat-key key || missing+=("lab-gateway-chat-key (key key)")
has open-webui-oidc client-secret || missing+=("open-webui-oidc (key client-secret)")
if ((${#missing[@]})); then
  echo "ERROR: Secret(s) missing in namespace $ns, or with an empty key: ${missing[*]}." >&2
  echo "Create them on the VM as in issues #87, #170 and #203 (see platform/open-webui/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secrets open-webui, lab-gateway-chat-key and open-webui-oidc present in $ns"
