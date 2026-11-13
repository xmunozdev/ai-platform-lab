#!/usr/bin/env bash
# Lab namespaces with Pod Security labels, LimitRange defaults and memory quotas (ADR 0011).
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
# Own field manager: the e2e-hello fixture applies `tools` with kubectl's default manager, and
# sharing it would let that apply drop the Pod Security labels.
kubectl --context "$KUBE_CONTEXT" apply --server-side --field-manager=lab-infra-k3s -k manifests/
# A new quota has no status until its controller fills it, and pods are refused until then
# ("status unknown for quota"), so components installed right after this would flake.
for ns in platform identity tools agents observability cert-manager flux-system; do
  kubectl --context "$KUBE_CONTEXT" -n "$ns" wait resourcequota/memory \
    --for=jsonpath='{.status.hard}' --timeout=60s >/dev/null
done
