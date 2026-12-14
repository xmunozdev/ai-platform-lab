#!/usr/bin/env bash
# check-secret.sh <namespace>: each hosted agent's Secret <agent>-client has a non-empty key
# client-secret (its Keycloak client's secret, same value as identity/keycloak-<agent>). The agents
# are the catalogs in manifests/ (catalog/hosted.py). Prints names only, never values. Created by
# the owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
cd "$(dirname "$0")"
missing=()
for f in manifests/*.json; do
  name="$(basename "$f" .json)-client"
  # The template prints "yes" or nothing: the value never leaves the API server response.
  has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret "$name" \
    -o go-template='{{if index .data "client-secret"}}yes{{end}}' 2>/dev/null || true)"
  [[ "$has" == yes ]] || missing+=("$name")
done
if ((${#missing[@]})); then
  echo "ERROR: missing in namespace $ns, or key client-secret empty: ${missing[*]}" >&2
  echo "Create them on the VM (see platform/hosted-agents/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Hosted agents' client Secrets present in $ns"
