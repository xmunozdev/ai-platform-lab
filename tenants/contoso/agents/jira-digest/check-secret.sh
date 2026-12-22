#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret jira-digest-agent-client has a non-empty key client-secret
# (client jira-digest-agent's secret, same value as in identity). Prints names only, never values.
# Created by the owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the value never leaves the API server response.
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret jira-digest-agent-client \
  -o go-template='{{if index .data "client-secret"}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret jira-digest-agent-client is missing in namespace $ns, or its key client-secret is empty." >&2
  echo "Create it on the VM (see tenants/contoso/agents/jira-digest/README.md, Secret). Values never go in Git." >&2
  exit 1
fi
echo "Secret jira-digest-agent-client present in $ns"
