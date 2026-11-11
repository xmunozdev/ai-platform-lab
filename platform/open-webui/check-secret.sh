#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret open-webui exists there with a non-empty key secret-key
# (#88 AC1). Prints names only, never values. Created by the owner (#87).
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the value never leaves the API server response.
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret open-webui \
  -o go-template='{{if index .data "secret-key"}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret open-webui is missing in namespace $ns, or lacks a non-empty key secret-key." >&2
  echo "Create it on the VM as in issue #87 (see platform/open-webui/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secret open-webui present in $ns (key secret-key)"
