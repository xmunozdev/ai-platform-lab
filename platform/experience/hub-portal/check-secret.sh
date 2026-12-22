#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret hub-portal-oauth exists there with non-empty keys
# client-secret and cookie-secret. Prints names only, never values. Created by the owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the values never leave the API server response.
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret hub-portal-oauth \
  -o go-template='{{if and (index .data "client-secret") (index .data "cookie-secret")}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret hub-portal-oauth is missing in namespace $ns, or lacks non-empty keys client-secret and cookie-secret." >&2
  echo "Create it on the VM (see platform/experience/hub-portal/README.md, Secret). Values never go in Git." >&2
  exit 1
fi
echo "Secret hub-portal-oauth present in $ns (keys client-secret, cookie-secret)"
