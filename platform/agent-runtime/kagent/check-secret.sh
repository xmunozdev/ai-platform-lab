#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret lab-gateway-chat-key has a non-empty key `key` (for agents
# opted in to listener chat). Prints names only, never values. Created by the owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the value never leaves the API server response.
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret lab-gateway-chat-key \
  -o go-template='{{if index .data "key"}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret lab-gateway-chat-key is missing in namespace $ns, or its key \`key\` is empty." >&2
  echo "Create it on the VM (see platform/experience/open-webui/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secret lab-gateway-chat-key present in $ns"
