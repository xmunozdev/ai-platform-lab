#!/usr/bin/env bash
# Keycloak + its Postgres in identity, realm lab-admin (#79, ADR 0016).
# Flux applies it (#140): flux/ holds a Kustomization (dependsOn = deps, wait: true on both
# Deployments and Job keycloak-master-frontend-url, which pins realm master to the tunnel without
# an exec) on manifests/. This script applies those Flux objects (the e2e overlay on k3d) and waits
# until they are Ready at the current revision. On the VM, lab-root applies them and install.sh doesn\'t run there.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
flux_installed || { echo "keycloak: Flux applies it (#140): install platform/flux first" >&2; exit 1; }
# e2e: the fake Secrets and the smoke helper policies stand in for the owner's step.
if [[ "$LAB_ENV" == e2e ]]; then
  k apply --server-side --field-manager=lab-keycloak -k e2e/ >/dev/null
  # Client lab-gateway-exchange's secret (#26): random, kept if it exists (realm import read it).
  k -n identity get secret keycloak-gateway-exchange >/dev/null 2>&1 ||
    k -n identity create secret generic keycloak-gateway-exchange --from-literal=client-secret="$(openssl rand -hex 32)" >/dev/null
fi
# The Secrets are the owner's (#78) and NodePort 30081 must answer on the VM's loopback only (#51,
# ADR 0012). Flux applies regardless (smoke repeats both checks, #140 AC3); fail here first.
./check-secrets.sh identity
../agentgateway/check-nodeports.sh
# 13 min: the Kustomization's own timeout is 12m (Keycloak's first boot, then the Job).
flux_apply platform/keycloak 780
