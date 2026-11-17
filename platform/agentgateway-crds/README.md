# agentgateway-crds

**Phase:** 2 · **Status:** live (#10)

The APIs that `platform/agentgateway` is configured with. It's a separate component because a
folder holds one chart, and CRDs must exist before the controller and the `Gateway` that use them.

- **Gateway API v1.6.3, standard channel**: `Gateway`, `GatewayClass`, `HTTPRoute`, … (10 CRDs)
  plus the upstream `safe-upgrades` ValidatingAdmissionPolicy. Vendored verbatim in
  `manifests/gateway-api-v1.6.3-standard.yaml` (source URL and sha256 in its header), so
  `check.sh` renders offline. v1.6.3 is the version the agentgateway v1.7.0 install docs pin.
- **`agentgateway-crds` chart v1.7.0** (`oci://cr.agentgateway.dev/charts`): `AgentgatewayBackend`,
  `AgentgatewayModel`, `AgentgatewayParameters`, `AgentgatewayPolicy`.

**Enterprise mapping:** the API contract of the L1 AI gateway (`docs/architecture.md` §4).
Gateway API is the standard Kubernetes ingress API, so the same objects carry LLM routes now and
MCP/JWT/CEL policy in Phases 5–6 (ADR 0002, ADR 0012).

## Install
Flux applies it (#138, ADR 0021). Deps: `infra/k3s`.

- `flux/sync.yaml` is Kustomization `agentgateway-crds`: `dependsOn: infra-k3s`, `wait: true`
  (every CRD Established, the HelmRelease Ready), `deletionPolicy: Orphan`.
- Its path `flux/release/` holds `manifests/` (the vendored Gateway API CRDs; a patch adds
  `kustomize.toolkit.fluxcd.io/prune: disabled`) and `helmrelease.yaml`:
  - OCIRepository `agentgateway-crds-chart`: the chart at the `chart.env` pin;
  - HelmRelease `agentgateway-crds`: release name and namespace as before (`platform`), so
    helm-controller adopted the release that `helm upgrade --install` made;
  - upgrade remediation is a rollback, drift detection is on;
  - a post-renderer adds `helm.sh/resource-policy: keep` to the chart's CRDs. They live in
    `templates/`, so the HelmRelease `crds` policies don't apply.
- `install.sh` applies the Flux objects (`flux/e2e` on k3d) and waits for them. On the VM,
  `lab-root` applies them from `main` and its `install.sh` runs on k3d only.

**Lifecycle (read before changing):**
- Never `helm uninstall agentgateway-crds`: it deletes the CRDs and every object of those kinds.
- `safe-upgrades` rejects Gateway API CRDs at v1.5 or older and experimental CRDs over standard
  ones, so a deploy rollback can't take them back below v1.6. Upgrades: read the agentgateway docs for the new version,
  vendor the new file, run e2e.

## Verify
`smoke.sh` (#10 AC1): `kubectl get crd agentgatewaymodels.agentgateway.dev` succeeds; the 10
Gateway API CRDs carry `bundle-version=v1.6.3`, `channel=standard`; Helm release
`agentgateway-crds` is chart `agentgateway-crds-v1.7.0`, deployed.

## Resources
None: no pods. Cluster-scoped objects: 14 CRDs, 1 ValidatingAdmissionPolicy + Binding.

## Secrets
None.

## Docs (pinned version)
- https://agentgateway.dev/docs/kubernetes/latest/install/helm/ (1.7.x)
- https://gateway-api.sigs.k8s.io/ (v1.6.3 release notes)
