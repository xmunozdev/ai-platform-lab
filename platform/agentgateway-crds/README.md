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
`install.sh`: server-side apply of `manifests/` (the CRDs are too big for client-side apply),
then `helm upgrade --install` of the chart (OCI, so no `--repo`; `--rollback-on-failure` is Helm
4's `--atomic`), then waits until every CRD is `Established`. Deps: `infra/k3s`.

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
