# mcp-gateway

`lab-gateway`'s `/mcp` (listeners `http` and `eval`, contoso JWT required): one MCP endpoint federating
Atlassian Rovo, our `contoso-hr`, GitHub (as the user) and our `web-search`. Config only, no pods. Clients hold no
credential for any (MCP gateway, like APIM with a Key Vault credential for a SaaS and OBO for our
API; ADRs 0019, 0020, 0025). Deps: `agentgateway`, `observability`, `keycloak`, `contoso-hr`,
`web-search`.

## How it works

Targets, role rules, tenant-binding skips and token exchanges are generated from
`tenants/contoso/tools/<server>.yaml` and `tenants/contoso/roles.yaml` by `python3 platform/catalog/mcp.py` (ADRs 0027, 0046): edit those, not the
marked blocks here.

- `manifests/mcp.yaml`: `AgentgatewayBackend lab-mcp` → `mcp.atlassian.com/v2/mcp`;
  HTTPRoute `/mcp`. Backend auth **overwrites** `Authorization` with Secret `atlassian-mcp`
  (no prefix, so `Basic …` is sent as-is). Target `contoso-hr` → `contoso-hr.tools:8080/mcp`;
  `github` → `api.githubcopilot.com/mcp/` (GitHub's MCP server; the allowlist hides all but ten tools);
  `web-search` → `web-search.tools:8080/mcp` with no credential (`auth: none`).
  `prefixMode: Never` keeps the servers' tool names (unique across targets). `FailOpen`: a
  target that is down only hides its tools.
- `manifests/token-exchange.yaml`: per-target (`sectionName: contoso-hr`) RFC 8693 exchange at
  Keycloak as `lab-gateway-exchange`; contoso-hr gets only the `aud: contoso-hr` token. The
  subject is `jwt.rawToken.unredacted()`: the JWT policy strips the header, and `preserveToken`
  would leak the user's token to model providers. Proxy egress to Keycloak lives here too.
- `manifests/linked-accounts.yaml`: GitHub gets the caller's own GitHub token. contoso-coder
  sends it on `/mcp` in `x-github-token`; v1.8.1 copies client headers to every target, so the
  route's traffic policy moves it into request metadata and removes the header first, and only
  the `github` target's backend policy sets it as `Authorization: Bearer`. Without one, GitHub
  answers 401 and FailOpen hides its tools.
- Real use (VM: Open WebUI, OpenCode) reads Jira/Confluence only from Atlassian Cloud; the
  `tenants/contoso/systems/fake-contoso` mock exists only in `e2e/` for CI (`flux_check.py`: no e2e object on the VM).
- Backend credentials are applied per request: a stateful session never carries another
  route's (upstream advisory GHSA-gghm-86rw-mm23).
- `manifests/tool-allowlist.yaml`: CEL Allow rules by the token's `groups` (a platform role's groups, `tenants/contoso/roles.yaml`; a platform identity's realm role stays `jwt.realm_access.roles`) on
  the tools: `employee` → five Rovo + `get_my_absences` + `web_search` + `web_fetch`; `manager`/`hr` →
  `get_team_absences`; `hr`/`finance` → `get_salary_bands`; `developer` with `azp`
  `contoso-coder` → six GitHub read and four write tools (only the agent holds the token); `agent-jira-digest` (an agent's
  client-credentials token) → `searchJiraIssuesUsingJql`, `getJiraIssue`. A hosted agent's token
  (`azp` = its client) gets only the tools whose catalog entry lists it (`contoso-coder`: the web
  and GitHub tools), whatever the user's roles; a tool without `agents` is refused to every hosted agent. The
  azp clause has no `has(jwt.azp)` guard on purpose: no `azp` fails the rule (closed). Filters
  `tools/list`; other calls
  get JSON-RPC error "unknown resource" and never reach a target. Rovo's token scopes and
  contoso-hr's row filter are the second layer. GitHub writes (ADR 0037): the first guardrail in
  `tenant-binding.yaml` rejects a write tool whose branch (`head` for a PR) doesn't start with
  `coder/`; merge, delete and settings tools are never allowed. `check-allowlist.sh` requires a role on
  every rule and rejects write verbs except those four, each only in an agent-only rule (runs before install).
- `manifests/tenant-binding.yaml`: MCP guardrails set `arguments.cloudId` from Flux
  `${cloudId}` (ConfigMap `flux-system/lab-settings`) and hide it from schemas. Only the
  **first** guardrails policy per backend is used: add processors here.
- With two targets, `mcp.tool.target` is not yet resolved in request guardrails (v1.8.1): match by
  tool name there (tenant binding skips the tools of every `tenantBinding: false` server).
- A caller without `aud: lab-gateway-exchange` (the agent's token) can't be exchanged: the
  contoso-hr target fails for it and FailOpen hides it (its role has no contoso-hr tool anyway).
- The listener's retry doesn't re-send a `tools/call` (a 503 reaches the server once, smoke);
  its 30 s timeout applies to `/mcp`.
- A new role lists its tools at the gateway with no realm change; contoso-hr decides salary, team and booking calls from `groups` and its own data.
- Flux `dependsOn: contoso-hr, web-search`: one that never gets Ready (bad image) also holds back
  changes here, although at runtime FailOpen keeps Rovo up.

## Owner config

Only the Rovo target (`atlassian`) uses Secret `atlassian-mcp`, `check-site.sh`, ConfigMap key `cloudId` and the
tenant binding in `manifests/tenant-binding.yaml` (that file also holds the GitHub write guardrails).

- Secret `platform/atlassian-mcp`, key `authorization` = `Basic base64(email:token)`,
  read-only scoped token, 90-day expiry. Expired token → Rovo's tools fail on /mcp: renew it first.
- Secret `platform/lab-gateway-exchange`, key `client-secret` = `identity/keycloak-gateway-exchange`'s.
  Wrong/missing → contoso-hr tools fail (Rovo unaffected).
- ConfigMap `flux-system/lab-settings`, key `cloudId` (site UUID). Missing → Kustomization not
  Ready, message names `lab-settings`.
- In substituted manifests write a literal `${…}` as `$${…}`.
- Rovo v2 lists and serves only its default tool set (not every tool its docs list; `?tools=all`
  is the full one): a catalog tool outside it gets "Tool not found". Check a new tool's name with the
  token's own `tools/list` first.

Docs: https://agentgateway.dev/docs/kubernetes/latest/mcp/ ·
[Rovo API token auth](https://support.atlassian.com/atlassian-rovo-mcp-server/docs/configuring-authentication-via-api-token)
