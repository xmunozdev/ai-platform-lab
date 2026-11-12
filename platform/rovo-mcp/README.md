# Rovo MCP (Atlassian behind lab-gateway)

**Phase:** 4 · **Status:** live (#114) · read-only allowlist planned (#115)

MCP clients (OpenCode's `jira-scout`, later kagent) call **`http://lab-gateway.platform.svc/mcp`**
(on the laptop: `http://127.0.0.1:8080/mcp` through the tunnel). The `lab-gateway` proxy is an MCP
server to them and an MCP client to Atlassian Rovo MCP (`https://mcp.atlassian.com/v2/mcp`). It
adds the credential from Secret `atlassian-mcp`, so **clients hold no Atlassian credential**
(ADR 0019). This component is configuration on the existing proxy. It runs no pods on the VM.

**Enterprise mapping:** MCP gateway (`docs/architecture.md` §4, "agentgateway (MCP side)"). One
governed entry for tools. Clients hold no SaaS credentials, every call is traced, and the
provider can be swapped behind a stable URL and stable tool names. It's like APIM in front of a
SaaS API with a Key Vault-held service credential.

## How it works

- `manifests/mcp.yaml` holds an `AgentgatewayBackend lab-mcp` with one MCP target, `atlassian`
  (static host, port 443, path `/v2/mcp`, StreamableHTTP, TLS). An `HTTPRoute rovo-mcp` on
  `lab-gateway`'s `http` listener sends `PathPrefix /mcp` to it.
- **Credential:** `policies.auth.secretRef` uses Secret `atlassian-mcp`, key `authorization`.
  `location.header: {name: Authorization}` has no `prefix`, so v1.7.0 writes the value as-is
  (`Basic base64(email:token)`). The default location would add `Bearer `. Backend auth
  *overwrites* the header, so a client's own `Authorization` never reaches Atlassian (smoke AC3).
- **Tool names:** `prefixMode: Never` keeps Rovo's names (`searchJiraIssuesUsingJql`, …). The
  v1.7.0 default (`Conditional`) would add a `atlassian_` prefix once Phase 6 adds a second
  target (contoso-hr) to `lab-mcp`. With `Never`, names must stay unique across targets.
- **Read-only:** for now, the token's read scopes are the only guard (#111). The gateway CEL
  allowlist on tool names comes in #115. Until then `tools/list` also shows the write tools.
- **Tracing:** the listener's tracing policy (`platform/agentgateway`, #14) covers `/mcp`. MCP
  spans carry `mcp.method.name`, `gen_ai.tool.name`, `mcp.target` and `mcp.session.id`, never
  the arguments or results (ADR 0014, smoke AC6). Smoke also checks that an upstream error which
  echoes the arguments doesn't reach the trace.
- **Retries and timeout:** the listener's retry (2 attempts on 429/5xx) and 30 s backend timeout
  (`platform/agentgateway`) apply to `/mcp` too. That's safe while only read tools are allowed.
  Revisit it before any write tool is allowed.
- **Failure mode:** `FailClosed` (the default). If Rovo can't be reached, `/mcp` sessions fail.
- **Network:** on the VM, the proxy uses its existing egress to public IPs on 443
  (`platform/agentgateway`). This component adds no VM NetworkPolicy. In e2e, `e2e/` adds the
  policies for the stand-in.

## Secrets

| Secret | Namespace | Keys | Created by |
|---|---|---|---|
| `atlassian-mcp` | platform | `authorization`: `Basic base64(email:token)`, a read-only scoped API token that expires after 90 days | owner, on the VM (#111 step 5) |

`install.sh` stops before changing anything if the Secret is missing or its value doesn't start
with `Basic ` (`check-secret.sh`, which prints names only). The controller resolves the Secret
into the proxy's config, so after a rotation (re-run #111 step 5) the new value is used without
a restart. e2e uses a fake Secret in `e2e/` (`fake-e2e@contoso.example:fake-token`).

`check-secret.sh` checks only the shape of the Secret. On the VM, smoke calls the real Rovo
(AC1, AC3, AC5). So an **expired or revoked token, or a Rovo outage, fails every deploy**, and
deploy.sh rolls back whatever was being deployed. If a deploy rolls back with `FAIL #114 AC1`,
renew the token (#111 steps 4–5) before you debug anything else.

## Install

Deps: `platform/agentgateway` (the proxy) and `platform/observability` (the trace stand-in for
AC6). `install.sh` (`KUBE_CONTEXT` and `LAB_ENV` required):

1. e2e only: apply `e2e/` (fake Secret, the Rovo stand-in, NetworkPolicies for it).
2. `check-secret.sh platform`: stop with a pointer to #111 if the Secret is missing.
3. Apply `manifests/` (VM) or `e2e/overlay` (e2e: the same with the target pointed at the
   stand-in, plain HTTP on 8080, same path and credential).
4. Wait for the backend to be `Accepted` and for the route's refs to be resolved.

## Verify

`smoke.sh` checks one AC each, from a curl pod labelled `lab.ai/gateway-client=true`:

- AC1: `initialize` + `tools/list` on `/mcp` return the upstream's tools. In e2e, every name is
  one of the stand-in's, unprefixed, and both read tools are listed. #115 can hide the write tools.
- AC2 (e2e): `tools/call searchJiraIssuesUsingJql` succeeds. The stand-in answers 401 unless
  `Authorization` is the Secret's value.
- AC3: a client-sent `Authorization: Basic Zm9vOmJhcg==` doesn't reach upstream. Control: the
  stand-in rejects it when called directly. Also, gateway clients can't reach the stand-in
  directly. On the VM, tools/list still works with that header; that's weaker, with no control.
- AC4: `check-secret.sh` fails clearly without the Secret, and `install.sh` runs it before it
  applies anything.
- AC5 (VM): Rovo's `tools/list` through the gateway includes `searchJiraIssuesUsingJql`.
- AC6 (e2e): Jaeger holds the call's span with the tool name. It has no argument canary, result
  text or credential, and no upstream error text.

The e2e stand-in (`e2e/mock.js`, nginx + njs, the same image as the gateway's `llm-mock`) is a
minimal StreamableHTTP MCP server with two read tools and two write tools named like Rovo's.

## Resources

VM: none (configuration only; the proxy's limits are in `platform/agentgateway`). e2e: the
stand-in uses 10m/16Mi requests and 100m/32Mi limits.

## Docs (pinned version)

- agentgateway v1.7.0 MCP backends: <https://agentgateway.dev/docs/kubernetes/latest/mcp/> (the
  `AgentgatewayBackend` schema is in `platform/agentgateway-crds`)
- Rovo MCP with an API token:
  <https://support.atlassian.com/atlassian-rovo-mcp-server/docs/configuring-authentication-via-api-token>
