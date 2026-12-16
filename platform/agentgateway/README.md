# agentgateway (`lab-gateway`)

The single front door for model and MCP traffic (AI gateway, like APIM AI Gateway). A
controller pushes config over xDS to the proxy `lab-gateway` in `platform`. Deps:
`infra/k3s`, `agentgateway-crds`, `observability`.

## Models (`manifests/models.yaml`)

Clients ask for an alias; concrete models are `Internal` (404 if named). Swapping a provider
touches only `models.yaml`.

| Alias | Failover chain | Use |
|---|---|---|
| `coder` | `gemini-flash` → `gemini-flash-lite` → `openrouter-gemma` | OpenCode (Groq's 8K tok/min is too small) |
| `fast` | `groq-gpt-oss-20b` → `groq-qwen-27b` → `gemini-flash-lite` → `openrouter-gemma` | small requests |
| `judge` | `groq-gpt-oss-120b` → `groq-qwen-27b` → `gemini-flash` → `openrouter-gemma` | evals |

Model `contoso-assistant` (`http`, `web`) is the hosted agent, shipped by `platform/hosted-agents`.
Aliases share models, so they share per-model quotas. OpenRouter `:free` (50 req/day) is always last.

## Listeners and auth (`manifests/auth.yaml`, ADR 0024)

- `http` :80 — laptop (`lab proxy`, via public-gateway's `api.lab` or the tunnel) and
  `lab.ai/gateway-client` pods; Strict JWT, issuer `…/realms/contoso`, aud `lab-gateway`; the
  `eval-ci-*` clients get 403 (they use `eval`). The controller fetches JWKS in-cluster (fails closed
  until it has them); the proxy strips the token upstream. `/mcp` lives here (`platform/rovo-mcp`).
- Budgets (`agent-budget.yaml`, one policy on the whole Gateway, so one bucket per `sub` across
  `http` and `web`): a token with a realm role `agent-*` gets 60 `/mcp` requests a minute and a
  model bucket of the agents' daily token budget (`# agents` line; the hub portal's form opens a
  PR changing it); realm role `platform-admin` has no budget; any other user token gets the
  users' daily model tokens (`# users`, the default) or their override (a condition on `preferred_username`, `# user <name>`; the portal's users form),
  shared by OpenCode and the web chat. Buckets refill at the budget a day (1/24 an hour; v1.8.1 has no Days
  unit; at most ~2× in any 24 h), provider-reported usage; then 429 (on `/mcp`: HTTP 200 with
  JSON-RPC error "rate limit exceeded", as MCP reports errors). `eval` keeps its own listener
  policy (it replaces the Gateway's); `chat` has no JWT, so no budget applies there.
- `eval` :8081 — CI from the internet via public-gateway's `auth.lab/eval` (ADR 0030; `eval.yaml`):
  Strict JWT as `http`, then only `azp` `eval-ci-employee` / `eval-ci-hr` (else 403); per `sub`
  60 `/mcp` requests a minute and a daily token bucket shaped like the agent budget, then 429.
  Only the public-gateway proxy reaches it. Models and `/mcp` attach to it.
- `web` :8082 — Open WebUI's models: contoso JWT (`aud: lab-gateway`) from client `open-webui`
  only (else 403); only the hosted agents, no alias (404): end users go through the agents. `chat`
  :8080 — opted-in kagent agents; static key `lab-gateway-chat-key`; gets the catalog's
  assistant prompt prepended (`chat-prompt.yaml`, generated).
- Laptop path: NodePort 30080 bound to 127.0.0.1 only (kube-proxy `nodeport-addresses`, set by
  `deploy/k3s-config.sh`); that bind plus SSH is the boundary.

## Gotchas (v1.8.1)

- Every span and OTLP log record gets standard attribute `agentgateway.user` = the token's email
  unless removed (`tracing.yaml` removes it in both): check new telemetry outputs for it.
- The client's User-Agent reaches the provider: Groq answers urllib's default
  (`Python-urllib/3.x`) with 403, and 403 doesn't fail over. Python clients set their own.
- **Budget buckets** live in memory per proxy: a `lab-gateway` restart, rollout or re-push
  of the policy refills every agent and user; a second replica would double the budget.
- `/mcp` (route and backend `lab-mcp`) ships in `platform/rovo-mcp`, not here: a `/mcp` client
  depends on `rovo-mcp` (without it the proxy answers 404).

- **Failover:** health `!has(response.code) || code >= 500 || code == 429`, evict 30 s
  (growing on repeats). Without `!has(...)` a hung model never evicts. Listener retry: 2
  attempts, 500 ms (a `/mcp` tools/call is sent once: the MCP backend doesn't replay it).
  Backend timeout 30 s (to headers; streams are never cut).
- `Retry-After` is ignored when eviction `duration` is set (docs say otherwise).
- Bodies are buffered, and replayed on retry, up to 2 MiB (`lab-gateway-body-limit` in
  `retry.yaml`; the proxy's own LLM default is 32 MiB, too much for its 256Mi limit).
- **Gemini tool schemas:** Gemini rejects `exclusiveMinimum/Maximum`, which v1.8.1 forwards
  (`ALLOWED_SCHEMA_FIELDS`), and an object schema without properties (tools without arguments,
  e.g. contoso-hr's). A `transformations` block on the Gemini models drops both.
  Remove when upstream stops forwarding them.
- **Groq `reasoning_content`:** Groq rejects it on later turns; a `messages` transformation on
  the Groq models drops it.
- **Gemini trailing assistant message** (OpenCode's max-steps prompt): re-sent as `user` by a
  transformation on the Gemini models.
- Keep the native `Gemini` provider: it carries Gemini 3 `thoughtSignature` inside tool-call ids.
- Tracing needs ReferenceGrant `agentgateway-tracing` in `observability` and controller env
  `AGW_BACKEND_REF_GRANT_MODE=route-and-policy`; without the grant spans silently stop while the
  policy still says Accepted. Spans are metadata only (ADR 0014); the one added attribute is
  `enduser.pseudo.id: jwt.sub` (Keycloak user UUID, listener `http` only; resolve it in the
  Keycloak console).
- **Audit records** (ADR 0036, `accessLog` in `tracing.yaml`): one OTLP log record per call to the
  collector → Grafana Cloud Logs, with `sub`, `agent` (`azp`), `tool`, `agw.ai.original_model`
  (alias), `decision`, status and trace ID; `error`/`mcp.error.message` are removed (they echo
  arguments). `decision` is `deny` on a 401/403 or a gateway refusal (`proxy.error.reason`): an
  `/mcp` allowlist refusal is HTTP 200 with a JSON-RPC error but reason `Authorization`.
- `gen_ai.request.model` on spans/metrics is the provider model; the alias is
  `agw.ai.original_model` (spans) / `backend` (metrics).
- Metrics on 15020 (`lab-gateway-metrics` Service), scraped by the collector; drop rules keep
  < 1000 series. Every metric also carries `caller` (agent role or `sub`) and `alias`
  (`backend.name`) from `tracing.yaml`: series grow with distinct callers. Token usage has no
  backend label of its own; `llm.originalModel` is empty and `llm.requestModel` is the provider model.
- Proxy Service must be ClusterIP (default LoadBalancer would bind host :80) and IPv6 off.
  `rawConfig` isn't validated: a wrong key crash-loops the proxy.
- Flux Kustomization uses `wait: false` + explicit health checks: the controller creates the
  proxy Deployment outside the inventory.
- `lab-gateway-chat-key` must hold exactly one key (every key is accepted, untrimmed).

## Secrets (owner, ns `platform`)

`llm-groq`, `llm-gemini`, `llm-openrouter` (key `Authorization`), `lab-gateway-chat-key` (key
`key`, same value in `agents`). `check-secrets.sh` prints names only.

## Debug

```bash
kubectl -n platform logs deploy/lab-gateway -f | grep -E 'original_model|retry'
```

Docs: https://agentgateway.dev/docs/kubernetes/latest/ (1.8.x). `AgentgatewayParameters` has no
schema: e2e is the real check; re-read the docs before upgrading.
