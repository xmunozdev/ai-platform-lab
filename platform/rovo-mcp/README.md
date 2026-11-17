# Rovo MCP (Atlassian behind lab-gateway)

**Phase:** 4 · **Status:** live (#114) · read-only tool allowlist (#115)

MCP clients (OpenCode's `jira-scout`, later kagent) call **`http://lab-gateway.platform.svc/mcp`**
(on the laptop: `http://127.0.0.1:8089/mcp`, `lab proxy` over the tunnel) with a realm `contoso`
access token: `/mcp` is on listener `http`, which requires one (#22). The `lab-gateway` proxy is an MCP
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
- **Read-only, two layers:** `manifests/tool-allowlist.yaml` (#115) is an `AgentgatewayPolicy`
  on `lab-mcp` with one MCP authorization rule, `action: Allow` and
  `mcp.tool.name in [...]`. In v1.7.0 an Allow rule filters `tools/list` to the matching tools
  and rejects a `tools/call` of any other tool at the gateway. The six tools:
  `searchJiraIssuesUsingJql`, `getJiraIssue`, `getJiraCurrentUser`, `searchConfluence`,
  `getConfluenceContent`, `listConfluenceSpaces`. The token's read scopes (#111) are the second
  layer, so a gap in one doesn't open writes. The rule applies to every target of `lab-mcp`:
  when Phase 6 adds contoso-hr, its tools must join the rule (#25 makes it role-based).
- **Allowlist check:** `check-allowlist.sh` reads that one manifest without a cluster. It fails
  unless the rule has exactly that shape (one expression, no `||`, no Deny rule) and no name
  starts with a write verb (`create`, `edit`, `update`, `delete`, `add`, `transition`, `manage`,
  `move`, `copy`, `archive`, `set`, `upload`; any letter case). `install.sh` runs it first, so a
  write tool never reaches the VM. To allow another read tool, add its name to the list.
- **Site (tenant binding, #129, ADR 0020):** `manifests/tenant-binding.yaml` is an
  `AgentgatewayPolicy rovo-mcp-tenant` with MCP guardrails (v1.7.0
  `spec.backend.mcp.guardrails`). On every `tools/call` to the `atlassian` target, a CEL
  `transform` sets `arguments.cloudId` from ConfigMap `lab-settings`, overwriting whatever the
  client sent. A second processor removes `cloudId` from the `tools/list` schemas, so models never
  see the parameter. Agents, prompts and golden sets never carry the site. `${cloudId}` in the
  manifest is substituted by Flux from that ConfigMap (#139). Guardrails run
  before MCP authorization (so they never change the tool name) and fail closed on a CEL error.
  The proxy keeps only the **first** guardrails policy per backend: add any further processor
  for `lab-mcp` to this policy. **Changing the site** = edit the ConfigMap, then re-run Deploy.
  A rollback doesn't prune `rovo-mcp-tenant` (plain manifests), so after a failed `#129 AC3`
  fix the ConfigMap or the token first: the old release's smoke makes no real call.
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

## Configuration

| ConfigMap | Namespace | Keys | Created by |
|---|---|---|---|
| `lab-settings` | flux-system | `cloudId`: the site's UUID (`https://<site>.atlassian.net/_edge/tenant_info`). Not a secret | owner, on the VM (#152) |

`lab-settings` is the lab's one ConfigMap for owner values that Flux writes into manifests
(`postBuild.substituteFrom`). Flux reads it only from the Kustomization's own namespace,
`flux-system`, so it lives there and not in `platform`. Later values are new keys in it. Without
it, or without the key, Kustomization `rovo-mcp` is not Ready, nothing is applied, and the
message names `lab-settings`. `check-site.sh` (smoke, and `install.sh` in e2e) reports a missing
ConfigMap, a value that isn't a UUID, or the nil UUID, with a pointer to #152. e2e uses a fake
site (`e2e/lab-settings.yaml`). kustomize-controller runs with
`StrictPostBuildSubstitutions`, so a missing key fails the build instead of becoming `''`.
The old ConfigMap `platform/atlassian-site` (#128) is read by nothing since #139: delete it once
#152 is done and a deploy is green.

Smoke reports it if the Secret is missing or its value doesn't start
with `Basic ` (`check-secret.sh`, which prints names only). The controller resolves the Secret
into the proxy's config, so after a rotation (re-run #111 step 5) the new value is used without
a restart. e2e uses a fake Secret in `e2e/` (`fake-e2e@contoso.example:fake-token`).

`check-secret.sh` checks only the shape of the Secret. On the VM, smoke calls the real Rovo
(AC1, AC3, AC5). So an **expired or revoked token, or a Rovo outage, fails every deploy**, and
deploy.sh rolls back whatever was being deployed. If a deploy rolls back with `FAIL #114 AC1`,
renew the token (#111 steps 4–5) before you debug anything else.

## Install

Deps: `platform/agentgateway` (the proxy) and `platform/observability` (the trace stand-in for
AC6). **Flux applies it** (#139, ADR 0021): `flux/sync.yaml` is Kustomization `rovo-mcp` on
`manifests/` (`dependsOn` agentgateway and observability, `wait: true`, `deletionPolicy:
Orphan`), with `postBuild.substituteFrom` ConfigMap `lab-settings` for `${cloudId}`.

- **Health checks** replace `install.sh`'s waits. kstatus reads none of these conditions, so
  `healthCheckExprs` say when each is Current: backend `lab-mcp` `Accepted`, HTTPRoute
  `ResolvedRefs`, both policies `Attached`. A status the controller hasn't written yet counts as
  in progress.
- **Substitution** touches only `${cloudId}`. Any other literal `${…}` in `manifests/` must be
  written `$${…}`, and a bare `$$` would become `$`. `check.sh` (`scripts/lib/flux_check.py`)
  fails if the substituted build differs from the plain one beyond the `${var}`s. The CEL in
  `tenant-binding.yaml` has no `$`.

On the VM, `lab-root` applies it from `main` and `deploy.sh` skips `install.sh`. `install.sh`
(k3d, `KUBE_CONTEXT` and `LAB_ENV` required):

0. `check-allowlist.sh`: stop if the allowlist lists a write tool (#115).
1. e2e only: apply `e2e/` (fake Secret, the Rovo stand-in, NetworkPolicies for it) and the fake
   `e2e/lab-settings.yaml` (in `flux-system`).
2. `check-secret.sh platform` and `check-site.sh flux-system`: stop with a pointer to #111 or
   #152.
3. Apply `flux/e2e/` and wait until Kustomization `rovo-mcp` is Ready at the pushed revision. The
   e2e overlay reads OCIRepository `lab` and points the target at the stand-in (`spec.patches`:
   plain HTTP on 8080, same path and credential).

## Verify

`smoke.sh` checks one AC each, from a curl pod labelled `lab.ai/gateway-client=true`:

- AC1: `initialize` + `tools/list` on `/mcp` return the upstream's tools. In e2e, every name is
  one of the stand-in's, unprefixed, and both Jira read tools are listed.
- AC2 (e2e): `tools/call searchJiraIssuesUsingJql` succeeds. The stand-in answers 401 unless
  `Authorization` is the Secret's value.
- AC3: a client-sent `Authorization: Basic Zm9vOmJhcg==` doesn't reach upstream. Control: the
  stand-in rejects it when called directly. Also, gateway clients can't reach the stand-in
  directly. On the VM, tools/list still works with that header; that's weaker, with no control.
- AC4: `check-secret.sh` fails clearly without the Secret; smoke runs it on the owner's Secret
  (#139 AC5).
- AC5 (VM): Rovo's `tools/list` through the gateway includes `searchJiraIssuesUsingJql`.
- AC6 (e2e): Jaeger holds the call's span with the tool name. It has no argument canary, result
  text or credential, and no upstream error text.

#115 (read-only allowlist):

- AC1 (e2e): `tools/list` equals the allowlist exactly. The stand-in's `createJiraIssue` and
  `editJiraIssue` are absent.
- AC2 (e2e): `tools/call createJiraIssue` and `editJiraIssue` are denied, and the stand-in's call
  counter (`GET /calls`) shows no call of them. Control: it counted #114 AC2's allowed call.
- AC3: `check-allowlist.sh` passes the manifest and fails on a copy with `createJiraIssue` added.
- AC4 (VM): Rovo's `tools/list` through the gateway has no tool outside the allowlist.

#129 (site binding):

- AC1: `check-site.sh` accepts the site in `flux-system/lab-settings`, fails clearly without the
  ConfigMap (points to #152), rejects non-UUIDs and the nil UUID.
- AC2 (e2e): a call without `cloudId` and one with `cloudId: other-site` both reach the stand-in
  with the configured site (`GET /cloudids`). `tools/list` shows no `cloudId` parameter.
- AC3 (VM): `getJiraIssue ITS-1`, without `cloudId`, returns `isError: false` and the fixture's
  summary. One real read per deploy: a token without scopes, a wrong site or unloaded data fails
  the deploy (#118 found the first by hand).

#139 (Flux):

- AC2: Kustomization `rovo-mcp` health-checks the backend, route and policies; both policies
  are `Attached`.
- AC3: the applied `rovo-mcp-tenant` holds `lab-settings`' `cloudId`, and no `${` is left. e2e:
  a throwaway copy in `tools` (no `lab-settings` there) is not Ready, applies nothing, and its
  message names `lab-settings`.
- AC5: `check-secret.sh` and `check-site.sh` pass on the owner's objects, same messages.
- `flux_ready`: Ready at the current revision, `dependsOn` = deps, no `lab-*` field manager left.

The e2e stand-in (`e2e/mock.js`, nginx + njs, the same image as the gateway's `llm-mock`) is a
minimal StreamableHTTP MCP server with the six allowlisted read tools and two write tools, named
like Rovo's. It counts every `tools/call` per tool and returns the counts on `GET /calls`, and records each
call's `cloudId` on `GET /cloudids`.

## Resources

VM: none (configuration only; the proxy's limits are in `platform/agentgateway`). e2e: the
stand-in uses 10m/16Mi requests and 100m/32Mi limits.

## Docs (pinned version)

- agentgateway v1.7.0 MCP authorization: `AgentgatewayPolicy.spec.backend.mcp.authorization` in
  the CRDs chart (`platform/agentgateway-crds`): an Allow rule filters list operations and
  rejects get/call operations on items it doesn't match

- agentgateway v1.7.0 MCP backends: <https://agentgateway.dev/docs/kubernetes/latest/mcp/> (the
  `AgentgatewayBackend` schema is in `platform/agentgateway-crds`)
- Rovo MCP with an API token:
  <https://support.atlassian.com/atlassian-rovo-mcp-server/docs/configuring-authentication-via-api-token>
