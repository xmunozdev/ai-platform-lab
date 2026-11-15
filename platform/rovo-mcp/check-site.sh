#!/usr/bin/env bash
# check-site.sh <namespace>: ConfigMap lab-settings there has key cloudId holding the Atlassian
# site's UUID (#129 AC1, ADR 0020). Prints the value on success: a site id isn't a secret.
# Created by the owner in flux-system (#152), where Flux reads it to substitute ${cloudId} in
# manifests/tenant-binding.yaml (#139). Smoke runs it (#139 AC5).
# check-site.sh --value <v>: only the format check, no cluster (smoke uses it).
set -euo pipefail
PLACEHOLDER=00000000-0000-0000-0000-000000000000 # the nil UUID, never a valid site
UUID='^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$'
valid() { [[ "$1" =~ $UUID && "$1" != "$PLACEHOLDER" ]]; }
if [[ "${1:-}" == --value ]]; then valid "${2:-}"; exit; fi
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-site.sh <namespace> | --value <cloudId>}"
v="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get configmap lab-settings -o jsonpath='{.data.cloudId}' 2>/dev/null || true)"
if ! valid "$v"; then
  echo "ERROR: ConfigMap lab-settings in namespace $ns is missing, or its key cloudId isn't the Atlassian site's UUID ('$v')." >&2
  echo "Create it on the VM as in issue #152 (see platform/rovo-mcp/README.md, Configuration)." >&2
  exit 1
fi
echo "$v"
