#!/usr/bin/env bash
# check-secrets.sh <namespace>: the provider Secrets agentgateway needs (#50 AC7) exist, each with
# a non-empty key Authorization. Prints names only, never values. Created by the owner (#9).
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secrets.sh <namespace>}"
missing=()
for s in llm-groq llm-gemini llm-openrouter; do
  # The template prints "yes" or nothing: the value itself never leaves the API server response.
  has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret "$s" \
    -o go-template='{{if index .data "Authorization"}}yes{{end}}' 2>/dev/null || true)"
  [[ "$has" == yes ]] || missing+=("$s")
done
if ((${#missing[@]})); then
  echo "ERROR: provider Secret(s) missing in namespace $ns, or without key Authorization: ${missing[*]}." >&2
  echo "Create them on the VM as in issue #9 (see platform/agentgateway/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "provider Secrets present in $ns: llm-groq llm-gemini llm-openrouter"
