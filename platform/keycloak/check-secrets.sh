#!/usr/bin/env bash
# check-secrets.sh <namespace>: the Secrets Keycloak needs exist there with non-empty keys.
# Prints names only, never values. Created by the owner.
set -euo pipefail
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-secrets.sh <namespace>}"
missing=()
for want in keycloak-admin:username keycloak-admin:password keycloak-db:password \
  keycloak-contoso-users:ana keycloak-contoso-users:luis \
  keycloak-contoso-users:marta keycloak-contoso-users:platform-admin \
  keycloak-gateway-exchange:client-secret keycloak-open-webui:client-secret \
  keycloak-contoso-assistant:client-secret \
  jira-digest-agent-client:client-secret keycloak-hub-portal:client-secret \
  keycloak-bootstrap-client:client-id keycloak-bootstrap-client:client-secret; do
  name="${want%%:*}" key="${want#*:}"
  # The template prints "yes" or nothing: the value never leaves the API server response.
  has="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get secret "$name" \
    -o go-template='{{if index .data "'"$key"'"}}yes{{end}}' 2>/dev/null || true)"
  [[ "$has" == yes ]] || missing+=("$name/$key")
done
if ((${#missing[@]})); then
  echo "ERROR: missing in namespace $ns (Secret/key): ${missing[*]}" >&2
  echo "Create them on the VM (see platform/keycloak/README.md, Secrets). Values never go in Git." >&2
  exit 1
fi
echo "Secrets keycloak-admin, keycloak-db, keycloak-contoso-users, keycloak-gateway-exchange, keycloak-contoso-assistant, keycloak-open-webui, jira-digest-agent-client, keycloak-hub-portal, keycloak-bootstrap-client present in $ns"
