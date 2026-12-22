# kagent-crds

CRDs for `platform/agent-runtime/kagent` (`Agent`, `ModelConfig`, `RemoteMCPServer`, …), separate so they exist
before the controller and before anything that uses them. Deps: `infra/k3s`.

- Chart `kagent-crds` 0.10.7 with `kmcp` off (no `MCPServer` CRD: the controller skips that
  watch when the kind is missing). A post-renderer adds `helm.sh/resource-policy: keep`.

**Never** `helm uninstall kagent-crds` (deletes every Agent and ModelConfig). Upgrade with
`platform/agent-runtime/kagent` (same version), after reading that version's docs, and regenerate the hub portal's
`field-docs.json` (platform/experience/hub-portal/README.md); run e2e.

Docs: https://kagent.dev/docs/kagent/introduction/installation (helm, 0.10.x).
