#!/usr/bin/env bash
# check-site.sh <namespace>: ConfigMap atlassian-site there has key cloudId holding the Atlassian
# site's UUID (#129 AC1, ADR 0020). Prints the value on success: a site id isn't a secret.
# Created by the owner (#128). install.sh renders it into manifests/tenant-binding.yaml.
# check-site.sh --value <v>: only the format check, no cluster (smoke uses it).
set -euo pipefail
PLACEHOLDER=00000000-0000-0000-0000-000000000000 # in manifests/tenant-binding.yaml, never valid
UUID='^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$'
valid() { [[ "$1" =~ $UUID && "$1" != "$PLACEHOLDER" ]]; }
if [[ "${1:-}" == --value ]]; then valid "${2:-}"; exit; fi
: "${KUBE_CONTEXT:?}"
ns="${1:?usage: check-site.sh <namespace> | --value <cloudId>}"
v="$(kubectl --context "$KUBE_CONTEXT" -n "$ns" get configmap atlassian-site -o jsonpath='{.data.cloudId}' 2>/dev/null || true)"
if ! valid "$v"; then
  echo "ERROR: ConfigMap atlassian-site in namespace $ns is missing, or its key cloudId isn't the site's UUID ('$v')." >&2
  echo "Create it on the VM as in issue #128 (see platform/rovo-mcp/README.md, Configuration)." >&2
  exit 1
fi
echo "$v"
