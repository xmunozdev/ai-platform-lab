# agentgateway-crds

CRDs for `platform/ai-gateway/agentgateway`, separate so they exist before the controller. Deps: `infra/k3s`.

- Gateway API v1.6.3 standard, vendored in `manifests/` (source + sha256 in the header), with
  the upstream `safe-upgrades` admission policy.
- Chart `agentgateway-crds` (`AgentgatewayBackend`, `-Model`, `-Parameters`, `-Policy`); a
  post-renderer adds `helm.sh/resource-policy: keep`.

**Never** `helm uninstall agentgateway-crds` (deletes every object of those kinds). Upgrade:
read the new agentgateway docs, vendor the new Gateway API file, run e2e.

Docs: https://agentgateway.dev/docs/kubernetes/latest/install/helm/
