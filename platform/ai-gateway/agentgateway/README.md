# agentgateway (`lab-gateway`)

The single front door for model and MCP traffic (like APIM AI Gateway): a controller pushes config over xDS to the proxy
`lab-gateway` in `platform`. Deps: `infra/k3s`, `agentgateway-crds`, `observability`.

- **Models** (`models.yaml`): clients ask for an alias (`coder` for OpenCode and agents, `fast`, `judge` for evals); its failover chain is there, OpenRouter
  `:free` (50 requests a day) last. Concrete models are `Internal` (404 if named). Aliases share models, so they share quotas.
- **Listeners** (`auth.yaml`, `eval.yaml`; ADRs 0024, 0030): `http` :80 (laptop and gateway clients, contoso JWT; aliases for builders only), `web` :8082 (Open WebUI's
  client, hosted agents only), `eval` :8081 (CI's `eval-ci-*` clients through public-gateway), `chat` :8080 (opted-in kagent agents, static key, no budget).
  The laptop path is NodePort 30080 bound to 127.0.0.1 (`deploy/k3s-config.sh`): that bind plus SSH is the boundary.
- **Budgets** (`agent-budget.yaml`): per `sub`, one bucket across `http` and `web`; `platform-admin` has none. Then 429 (on `/mcp`: HTTP 200 with a JSON-RPC error).
- **Guardrails** (ADR 0043): on each concrete model, plus the `guardrails` webhook, `FailClosed`: down → model calls fail. Hosted agents are guarded on their inner calls.
- **Telemetry** (`tracing.yaml`; ADRs 0014, 0036): metadata-only spans and one audit record per call; metrics on 15020 carry `caller` and `alias`.
- `/mcp` ships in `platform/ai-gateway/mcp-gateway`, the hosted agents' models in `platform/agent-runtime/hosted-agents`.

## Gotchas (v1.8.1; provider quirks are commented in `models.yaml`)

- e2e: the Gemini mock (`reply_gemini` in `e2e/mock.js`) serves alias `coder`, not the OpenAI one: behaviour a smoke relies on goes there.
- An alias can't carry policies: authorization and guardrails go on each concrete model. Keep the native `Gemini` provider: it carries `thoughtSignature` in tool-call ids.
- Buckets live in the proxy's memory: a restart or a re-push of the policy refills them; a second replica would double the budget.
- New telemetry output: check it for `agentgateway.user` (the token's email, a standard attribute) and remove it. Token usage by alias: only the `alias` label has it.
- Providers see the client's User-Agent: Groq answers `Python-urllib/3.x` with 403, which doesn't fail over.
- A model that hangs evicts only with `!has(response.code)` in the health rule; `Retry-After` is ignored when eviction `duration` is set (the docs say otherwise).
- Without ReferenceGrant `agentgateway-tracing` spans silently stop while the policy still says Accepted.
- An `/mcp` allowlist refusal is HTTP 200: find it by `proxy.error.reason` `Authorization` (audit `decision: deny`).
- The proxy Service must be ClusterIP (the default LoadBalancer binds host :80). `rawConfig` isn't validated: a wrong key crash-loops the proxy;
  `AgentgatewayParameters` has no schema either, so e2e is the real check.
- `lab-gateway-chat-key` must hold exactly one key: every key in it is accepted, untrimmed.

**Secrets** (owner, ns `platform`): `llm-groq`, `llm-gemini`, `llm-openrouter` (key `Authorization`), `lab-gateway-chat-key` (`key`, same value in `agents`).

Debug: `kubectl -n platform logs deploy/lab-gateway -f | grep -E 'original_model|retry'`

Docs: https://agentgateway.dev/docs/kubernetes/latest/ (1.8.x; re-read before upgrading)
