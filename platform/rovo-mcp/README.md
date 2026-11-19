# rovo-mcp

`lab-gateway`'s `/mcp` (listener `http`, contoso JWT required): one MCP endpoint federating
Atlassian Rovo and our `contoso-hr`. Config only, no pods. Clients hold no credential for either
(MCP gateway, like APIM with a Key Vault credential for a SaaS and OBO for our API; ADRs 0019,
0020, 0025). Deps: `agentgateway`, `observability`, `keycloak`, `contoso-hr`.

## How it works

Targets, role rules, tenant-binding skips and token exchanges are generated from
`catalog/mcp/<server>.yaml` by `python3 catalog/mcp.py` (ADR 0027): edit those, not the
marked blocks here.

- `manifests/mcp.yaml`: `AgentgatewayBackend lab-mcp` → `mcp.atlassian.com/v2/mcp`;
  HTTPRoute `/mcp`. Backend auth **overwrites** `Authorization` with Secret `atlassian-mcp`
  (no prefix, so `Basic …` is sent as-is). Target `contoso-hr` → `contoso-hr.tools:8080/mcp`.
  `prefixMode: Never` keeps the servers' tool names (unique across targets). `FailOpen`: a
  target that is down only hides its tools.
- `manifests/token-exchange.yaml`: per-target (`sectionName: contoso-hr`) RFC 8693 exchange at
  Keycloak as `lab-gateway-exchange`; contoso-hr gets only the `aud: contoso-hr` token. The
  subject is `jwt.rawToken.unredacted()`: the JWT policy strips the header, and `preserveToken`
  would leak the user's token to model providers. Proxy egress to Keycloak lives here too.
- `manifests/tool-allowlist.yaml`: CEL Allow rules by realm role (`jwt.realm_access.roles`) on
  nine read tools: `employee` → six Rovo + `get_my_absences`; `manager`/`hr` →
  `get_team_absences`; `hr`/`finance` → `get_salary_bands`. Filters `tools/list`; other calls
  get JSON-RPC error "unknown resource" and never reach a target. Rovo's token scopes and
  contoso-hr's row filter are the second layer. `check-allowlist.sh` requires a role on every
  rule and rejects write verbs (runs before install).
- `manifests/tenant-binding.yaml`: MCP guardrails set `arguments.cloudId` from Flux
  `${cloudId}` (ConfigMap `flux-system/lab-settings`) and hide it from schemas. Only the
  **first** guardrails policy per backend is used: add processors here.
- With two targets, `mcp.tool.target` is not yet resolved in request guardrails (v1.7.0): match by
  tool name there (tenant binding skips contoso-hr's three tools).
- Retries/timeout of the listener apply to `/mcp`: revisit before allowing any write tool.
- Flux `dependsOn: contoso-hr`: a contoso-hr that never gets Ready (bad image) also holds back
  changes here, although at runtime FailOpen keeps Rovo up.

## Owner config

- Secret `platform/atlassian-mcp`, key `authorization` = `Basic base64(email:token)`,
  read-only scoped token, 90-day expiry. Expired token → `FAIL #114 AC1`: renew it first.
- Secret `platform/lab-gateway-exchange`, key `client-secret` = `identity/keycloak-gateway-exchange`'s.
  Wrong/missing → contoso-hr tools fail (Rovo unaffected).
- ConfigMap `flux-system/lab-settings`, key `cloudId` (site UUID). Missing → Kustomization not
  Ready, message names `lab-settings`.
- In substituted manifests write a literal `${…}` as `$${…}`.

Docs: https://agentgateway.dev/docs/kubernetes/latest/mcp/ ·
[Rovo API token auth](https://support.atlassian.com/atlassian-rovo-mcp-server/docs/configuring-authentication-via-api-token)
