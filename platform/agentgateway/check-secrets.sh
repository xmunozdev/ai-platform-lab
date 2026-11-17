#!/usr/bin/env bash
# check-secrets.sh <namespace>: the provider Secrets agentgateway needs (#50 AC7) exist, each with
# a non-empty key Authorization, and listener chat's Secret lab-gateway-chat-key has a non-empty
# key `key` (#22). Prints names only, never values. Created by the owner (#9, #170).
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secrets.sh <namespace>}"
missing=()
# has <secret> <key>: the template prints "yes" or nothing, so the value never leaves the API server.
has() {
  [[ "$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret "$1" \
    -o go-template="{{if index .data \"$2\"}}yes{{end}}" 2>/dev/null || true)" == yes ]]
}
for s in llm-groq llm-gemini llm-openrouter; do has "$s" Authorization || missing+=("$s"); done
has lab-gateway-chat-key key || missing+=(lab-gateway-chat-key)
if ((${#missing[@]})); then
  echo "ERROR: Secret(s) missing in namespace $ns, or without their key: ${missing[*]}." >&2
  echo "Create them on the VM as in issues #9 and #170 (see platform/agentgateway/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secrets present in $ns: llm-groq llm-gemini llm-openrouter lab-gateway-chat-key"
