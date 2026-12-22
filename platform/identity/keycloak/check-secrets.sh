#!/usr/bin/env bash
# check-secrets.sh <namespace>: the Secrets Keycloak needs exist there with non-empty keys.
# Prints names only, never values. Created by the owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secrets.sh <namespace>}"
missing=()
wants=(keycloak-admin:username keycloak-admin:password keycloak-db:password
  keycloak-contoso-users:ana keycloak-contoso-users:luis
  keycloak-contoso-users:marta keycloak-contoso-users:platform-admin
  keycloak-gateway-exchange:client-secret keycloak-open-webui:client-secret
  jira-digest-agent-client:client-secret keycloak-hub-portal:client-secret
  keycloak-bootstrap-client:client-id keycloak-bootstrap-client:client-secret
  keycloak-github-idp:client-id keycloak-github-idp:client-secret
)
for want in "${wants[@]}"; do
  name="${want%%:*}" key="${want#*:}"
  # The template prints "yes" or nothing: the value never leaves the API server response.
  has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret "$name" \
    -o go-template='{{if index .data "'"$key"'"}}yes{{end}}' 2>/dev/null || true)"
  [[ "$has" == yes ]] || missing+=("$name/$key")
done
if ((${#missing[@]})); then
  echo "ERROR: missing in namespace $ns (Secret/key): ${missing[*]}" >&2
  echo "Create them on the VM (see platform/identity/keycloak/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secrets $(printf '%s\n' "${wants[@]%%:*}" | sort -u | paste -sd, - | sed 's/,/, /g') present in $ns"
