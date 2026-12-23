# mcp-gateway

`lab-gateway`'s `/mcp` (listeners `http` and `eval`, contoso JWT required): one MCP endpoint over Atlassian Rovo, `contoso-hr`, GitHub and `web-search` (like APIM with a Key Vault
credential for a SaaS and OBO for our API; ADRs 0019, 0020, 0025). Config only, no pods. Deps: `agentgateway`, `observability`, `keycloak`.

Targets, role rules, tenant-binding skips and token exchanges are generated from the MCP catalog entries (`<component>/mcp-server.yaml`, SaaS: `tenants/contoso/tools/<server>.yaml`)
and `tenants/contoso/roles.yaml` by `python3 platform/catalog/mcp.py` (ADRs 0027, 0046): edit those, not the marked blocks. In `manifests/` (each file explains itself):

- `mcp.yaml`: the targets, static for SaaS; a server in the cluster registers itself by its Service (`platform/catalog/README.md`). Tool names are unique across them (`prefixMode: Never`); a target that is down only hides its tools (`FailOpen`).
- `token-exchange.yaml`: contoso-hr gets only the user's token exchanged for `aud: contoso-hr`; it filters rows itself.
- `linked-accounts.yaml`: GitHub gets the caller's own token from `x-github-token`, removed before the other targets see it. None → 401, tools hidden.
- `tool-allowlist.yaml`: who may use which tool, by `groups`, realm role or hosted agent (`azp`). Another call is an "unknown resource" error and reaches no target.
  `check-allowlist.sh` rejects a rule without a role and any write verb outside its short list. A GitHub write only goes to a `coder/` branch (ADR 0037).
- `tenant-binding.yaml`: guardrails that set `cloudId` for Rovo and hide it from schemas, and hold the GitHub write rule.

## Gotchas (v1.8.1)

- The allowlist's `azp` clause has no `has(jwt.azp)` guard on purpose: a token without `azp` fails the rule (closed).
- Only the first guardrails policy per backend is used: add processors to `tenant-binding.yaml`. `mcp.tool.target` isn't resolved in request guardrails: match by tool name.
- Client headers go to every target: a credential in one must be moved to request metadata and removed first. `preserveToken` would leak the user's token to model providers.
- Backend credentials are per request, so a stateful session never carries another route's (GHSA-gghm-86rw-mm23): check it on upgrades.
- A caller without `aud: lab-gateway-exchange` (an unattended agent) can't be exchanged: contoso-hr's tools are hidden from it.
- A `tools/call` is sent once (never retried) and has the listener's 30 s timeout.
- The servers depend on this component, not the reverse: a local e2e of it needs them named too (`--changed` adds them).
- An open session stays on the pod of an in-cluster server it started with: after that pod restarts, open a new one.
- Rovo v2 serves only its default tool set (`?tools=all` is the full one): another tool is "Tool not found". Check a new tool's name with the token's own `tools/list`.
- The `tenants/contoso/systems/fake-contoso` mock is for e2e only: the VM reads Jira and Confluence from Atlassian Cloud.

**Owner config:** Secret `platform/atlassian-mcp`, key `authorization` = `Basic base64(email:token)` (read-only scopes, 90 days; expired → Rovo's tools fail) ·
Secret `platform/lab-gateway-exchange`, key `client-secret` = `identity/keycloak-gateway-exchange`'s (wrong → contoso-hr's tools fail) ·
ConfigMap `flux-system/lab-settings`, key `cloudId` (site UUID; missing → Kustomization not Ready).

Docs: https://agentgateway.dev/docs/kubernetes/latest/mcp/ ·
[Rovo API token auth](https://support.atlassian.com/atlassian-rovo-mcp-server/docs/configuring-authentication-via-api-token)
