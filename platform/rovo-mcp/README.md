# rovo-mcp

Atlassian Rovo MCP behind `lab-gateway` at `/mcp` (listener `http`, contoso JWT required).
Config only, no pods. Clients hold no Atlassian credential (MCP gateway, like APIM in front of
a SaaS API with a Key Vault credential; ADRs 0019, 0020). Deps: `agentgateway`, `observability`.

## How it works

- `manifests/mcp.yaml`: `AgentgatewayBackend lab-mcp` → `mcp.atlassian.com/v2/mcp`;
  HTTPRoute `/mcp`. Backend auth **overwrites** `Authorization` with Secret `atlassian-mcp`
  (no prefix, so `Basic …` is sent as-is). `prefixMode: Never` keeps Rovo's tool names.
- `manifests/tool-allowlist.yaml`: one CEL Allow rule on six read tools; filters `tools/list`
  and denies other calls. The token's read scopes are the second layer.
  `check-allowlist.sh` rejects write verbs (runs before install).
- `manifests/tenant-binding.yaml`: MCP guardrails set `arguments.cloudId` from Flux
  `${cloudId}` (ConfigMap `flux-system/lab-settings`) and hide it from schemas. Only the
  **first** guardrails policy per backend is used: add processors here.
- Retries/timeout of the listener apply to `/mcp`: revisit before allowing any write tool.

## Owner config

- Secret `platform/atlassian-mcp`, key `authorization` = `Basic base64(email:token)`,
  read-only scoped token, 90-day expiry. Expired token → the smoke's tools/list check fails: renew it first.
- ConfigMap `flux-system/lab-settings`, key `cloudId` (site UUID). Missing → Kustomization not
  Ready, message names `lab-settings`.
- In substituted manifests write a literal `${…}` as `$${…}`.

Docs: https://agentgateway.dev/docs/kubernetes/latest/mcp/ ·
[Rovo API token auth](https://support.atlassian.com/atlassian-rovo-mcp-server/docs/configuring-authentication-via-api-token)
