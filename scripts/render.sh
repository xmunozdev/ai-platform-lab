#!/usr/bin/env bash
# Render a component's manifests without a cluster: render.sh <component> [vm|e2e]
# Helm: chart.env (CHART_REPO, CHART, CHART_VERSION, RELEASE, NAMESPACE) + values.yaml
# [+ values-<env>.yaml]. Kustomize: manifests/. e2e adds the component's e2e/ folder.
set -euo pipefail
comp="${1:?usage: render.sh <component> [vm|e2e]}"; env="${2:-vm}"
cd "$(dirname "$0")/../$comp"

if [[ -f chart.env ]]; then
  # shellcheck disable=SC1091
  source ./chart.env
  : "${CHART:?chart.env needs CHART}" "${CHART_VERSION:?chart.env needs CHART_VERSION}"
  : "${RELEASE:?chart.env needs RELEASE}" "${NAMESPACE:?chart.env needs NAMESPACE}"
  args=(template "$RELEASE" "$CHART" --version "$CHART_VERSION" --namespace "$NAMESPACE")
  [[ -n "${CHART_REPO:-}" ]] && args+=(--repo "$CHART_REPO")
  [[ -f values.yaml ]] && args+=(-f values.yaml)
  [[ -f "values-$env.yaml" ]] && args+=(-f "values-$env.yaml")
  # OCI charts make helm print "Pulled: …" and "Digest: …" on stderr; check.sh merges stderr into
  # the YAML it validates, so drop those two lines and keep real errors.
  helm "${args[@]}" 2> >(grep -vE '^(Pulled|Digest): ' >&2 || true)
  echo "---"
fi
if [[ -f manifests/kustomization.yaml ]]; then
  kubectl kustomize --load-restrictor LoadRestrictionsNone manifests  # as Flux does: overlays share files
  echo "---"
fi
if [[ "$env" == e2e && -d e2e ]]; then
  if [[ -f e2e/kustomization.yaml ]]; then kubectl kustomize e2e; else cat e2e/*.yaml; fi
fi
