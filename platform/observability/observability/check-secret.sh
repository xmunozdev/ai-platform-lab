#!/usr/bin/env bash
# check-secret.sh <namespace>: Secret grafana-cloud-otlp exists there with non-empty keys
# endpoint, username and password. Prints names only, never values. Created by the
# owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secret.sh <namespace>}"
# The template prints "yes" or nothing: the values never leave the API server response.
has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret grafana-cloud-otlp \
  -o go-template='{{if and (index .data "endpoint") (index .data "username") (index .data "password")}}yes{{end}}' 2>/dev/null || true)"
if [[ "$has" != yes ]]; then
  echo "ERROR: Secret grafana-cloud-otlp is missing in namespace $ns, or lacks a non-empty key endpoint, username or password." >&2
  echo "Create it on the VM (see platform/observability/observability/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secret grafana-cloud-otlp present in $ns (keys endpoint, username, password)"
