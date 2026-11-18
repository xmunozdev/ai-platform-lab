# agentgateway

**Phase:** 2, 5, 6 · **Status:** controller + Gateway (#10), model aliases (#50), laptop NodePort (#51), failover (#11) with a backend timeout (#107), traces (#14), metrics (#71) and JWT auth (#22) live

The single front door for model, MCP and A2A traffic, in Kubernetes mode: a **controller**
(control plane) watches Gateway API and agentgateway objects and pushes config over xDS to the
**proxy** (data plane) it deploys for each `Gateway`.

- #10: controller and Gateway `lab-gateway` in `platform`.
- #50: model aliases `coder`, `fast`, `judge` in front of free providers; gateway-only egress.
- #51: loopback-only NodePort 30080 for the laptop's SSH tunnel.
- #11: failover chains per alias, health-based eviction, retry on the listener; #107: a 30 s
  backend timeout, so a provider that hangs is failed over too.
- #14: every request traced to the OTel collector, metadata only (ADR 0014).
- #71: the proxy's Prometheus metrics, scraped by the OTel collector every 30 s.
- #80: the same controller also runs a second Gateway, `public-gateway`, the lab's public entry.
  It lives in its own component, [`platform/public-gateway`](../public-gateway/README.md), so it
  stays separate from this model gateway.
- #22: listener `http` admits only realm-`contoso` JWTs; Open WebUI uses listener `chat` with a
  static key (ADR 0024). Phase 6: MCP federation, CEL authz, token exchange.

**Enterprise mapping:** L1 AI gateway (`docs/architecture.md` §4), like Azure APIM AI Gateway:
the controller is the management plane, the proxy is the gateway unit. ADRs 0002, 0012.

## Model aliases (#50)

Clients ask for a capability, not a vendor model: `POST /v1/chat/completions` on
`http://lab-gateway.platform.svc` with `model` set to an alias. Each alias is a public virtual
`AgentgatewayModel`; the concrete provider models are `Internal`, so a request naming one (or any
unknown model) gets `404 model_not_found`. `GET /v1/models` lists only the aliases. Models attach
to the Gateway listener directly (no HTTPRoute) and are defined in `manifests/models.yaml`.

| Alias | Failover chain, priority 0 → last (#11) | Why |
|---|---|---|
| `coder` | `gemini-flash` → `gemini-flash-lite` → `openrouter-gemma` | large context; no Groq tier, because Groq's free 8K tokens/min is too small for OpenCode |
| `fast` | `groq-gpt-oss-20b` → `groq-qwen-27b` → `gemini-flash-lite` → `openrouter-gemma` | lowest latency first |
| `judge` | `groq-gpt-oss-120b` → `groq-qwen-27b` → `gemini-flash` → `openrouter-gemma` | strongest free models first, for evals |

| Concrete model (resource) | Provider · model ID |
|---|---|
| `groq-gpt-oss-20b` | Groq · `openai/gpt-oss-20b` |
| `groq-gpt-oss-120b` | Groq · `openai/gpt-oss-120b` |
| `groq-qwen-27b` | Groq · `qwen/qwen3.8-27b` |
| `gemini-flash` | Gemini · `gemini-3.6-flash` |
| `gemini-flash-lite` | Gemini · `gemini-3.5-flash-lite` |
| `openrouter-gemma` | OpenRouter · `google/gemma-4-31b-it:free` (50 requests/day, so only ever last) |

Model IDs were picked from the free-tier lists on 2026-11-08 and 2026-11-09 (Gemini 2.5 Flash
is deprecated; OpenRouter has no free gpt-oss). Groq and Gemini limits are per model, so a second
model on the same provider is a real middle tier. Groq shut down its Llama models on 2026-08-16
(console.groq.com/docs/deprecations); `qwen/qwen3.8-27b` is its only other free chat model, and
it is a **Preview** model. If a middle tier is withdrawn, it answers 4xx, which neither retries
nor evicts, so `fast`/`judge` fail for 30 s after a 429. Recheck the Groq deprecations page when a
priority-0 model rate-limits.

Aliases share models, and so share quotas. `fast` and `judge` both fall back to `groq-qwen-27b`.
`gemini-flash-lite` is `coder`'s second tier and `fast`'s third. `gemini-flash` is `coder`'s
first tier and `judge`'s third. Failover traffic from one alias spends another's per-model quota.
Swapping a provider is a change to `models.yaml` only; clients keep their alias.

## Failover (#11)

- **Chain:** each alias is `virtualModel.failover`. The lowest priority serves while healthy.
  The next priority takes over only when every target of the current one is evicted.
- **Health:** every concrete model has `policies.health.unhealthyCondition:
  '!has(response.code) || response.code >= 500 || response.code == 429'` and
  `eviction: {duration: 30s, consecutiveFailures: 1}`. One 429, 5xx or timeout evicts the model
  for 30 s. Each repeat eviction in a row lasts 30 s longer (60 s, 90 s, …), and a success resets
  that. `!has(response.code)` (#107) is an attempt that got no response: a timeout or a connection
  failure. v1.7.0 evaluates the condition with no `response` then. `response.code` alone is a
  CEL error, which counts as healthy, so without it a hung model is retried and never evicted.
- **Retry:** `AgentgatewayPolicy lab-gateway-retry` (`manifests/retry.yaml`) on the `http`
  listener: `attempts: 2, backoff: 500ms, codes: [429, 500, 502, 503, 504]`. The request that
  hit the 429 is re-sent and lands on the next priority, so the client still gets 200. The backoff
  gives the eviction time to land first. Policies can't target a model, so the whole listener
  (MCP/A2A later too) has this retry.
- **Timeout (#107):** `AgentgatewayPolicy lab-gateway-timeout` (`manifests/timeout.yaml`) sets
  `backend.http.requestTimeout: 30s` on the `http` listener. Without it, a provider that hangs
  (seen with `gemini-3.6-flash` on the VM) is never failed over: eviction and retry only react
  to a response. With it, the hung attempt ends as a 504 after 30 s, the model is evicted and the
  retry lands on the next priority, so the client gets 200 in about 31 s. The deadline is to the
  response **headers**: a streamed reply (OpenCode, Open WebUI) is never cut once it starts, but
  a non-streaming reply that takes over 30 s to arrive is cut, retried elsewhere and evicts its
  model. v1.7.0 has no timeout on `AgentgatewayModel`, so it covers the whole listener.
- **64 KiB limit:** v1.7.0 buffers a request body for replay only up to 64 KiB (`MAX_BUFFERED_BYTES`,
  hard-coded). A bigger request (a long OpenCode `coder` prompt) that hits the 429 gets it once.
  The provider is still evicted, so the next request fails over. The owner accepted this on #11;
  e2e records it.
- **Retry-After:** the failover docs say a provider's `Retry-After` overrides the eviction
  duration. The v1.7.0 code does the opposite: `Retry-After` (or `retry-after-ms`,
  `x-ratelimit-reset*`) is used only when `duration` is unset. With `duration: 30s` it is
  ignored. e2e shows the mock's `Retry-After: 1` doesn't shorten the 30 s.
- **All tiers evicted:** the gateway still sends to an evicted target, so the client gets that
  provider's 429.
- **Logs:** the proxy's access log names the alias and who served it:
  `agw.ai.original_model=coder gen_ai.provider.name=gcp.gemini gen_ai.request.model=gemini-3.6-flash`,
  plus `retry.attempt` on a retry. Watch failover with
  `kubectl -n platform logs deploy/lab-gateway -f | grep -E 'original_model|retry'`.

v1.7.0 behaviour worth knowing: the `Gemini` provider calls Google's native
`…/v1beta/models/<id>:generateContent` and translates, rather than the OpenAI-compatible path;
a key starting with `AIza` is sent as `x-goog-api-key`. `secretRef.key` is left at its default
(`Authorization`), which also strips a `Bearer ` prefix.

**Clients:** a pod in `platform` labelled `lab.ai/gateway-client: "true"` may connect to listener
`http` (:80) and must send a contoso JWT; Open WebUI (`lab.ai/gateway-chat-client: "true"` in
`agents`) may connect only to listener `chat` (:8080) and sends the static key (#22, see
Authentication). Each client namespace has its own egress policy (`lab-gateway-clients` in
`platform`; Open WebUI's own policy in `agents`).

```bash
kubectl -n platform get agentgatewaymodels   # 9 models; coder/fast/judge carry virtualModel.failover
```

## Gemini tool schemas (#65)

OpenCode's built-in tools declare parameters such as `{"type":"integer","exclusiveMinimum":0}`
(zod's `.positive()`). agentgateway v1.7.0 converts OpenAI tools to Gemini
`functionDeclarations`. Its schema allowlist (`crates/llm/src/conversion/vertex_gemini.rs`,
`ALLOWED_SCHEMA_FIELDS`) keeps `exclusiveMinimum` and `exclusiveMaximum`, but the Gemini API
rejects both: `400 Invalid JSON payload received. Unknown name "exclusiveMinimum" … Cannot find
field`. Without a workaround, every OpenCode request to `coder` fails. `main` has the same list
as of 2026-11-09.

**Workaround:** `gemini-flash` and `gemini-flash-lite` carry `policies.transformations` on
`tools`. The expression rewrites the tools as compact JSON and drops both keys when their value
is a number, `true`, `false` or `null`. It runs before the OpenAI→Gemini conversion and again
for whichever Gemini model a failover attempt picks.
- Message text, Groq and OpenRouter requests are untouched.
- A tool property *named* `exclusiveMinimum` (an object) survives.
- If the expression ever errors, the gateway drops `tools` silently. `#65 AC1` would catch that.
- `response_format.json_schema` takes the same path and isn't covered. OpenCode doesn't send it.
- Only the native Gemini models are covered. `coder`'s last tier (`openrouter-gemma`) gets the
  raw schema, and it's untested whether OpenRouter's Gemma accepts `exclusiveMinimum`.
- A string value (`"exclusiveMinimum":"5"`) isn't matched. JSON Schema uses numbers there.

**Thought signatures:** Gemini 3 needs each tool call's `thoughtSignature` back on the next
turn. The native `Gemini` provider keeps it inside the tool-call `id` (`…__thought__<sig>`),
which every OpenAI client echoes back. That's why we keep the native provider rather than
Google's OpenAI-compatible endpoint. There the signature travels in `extra_content`, and a turn
without it gets `400 … missing a thought_signature` (checked by the owner on 2026-11-09).

**Size:** the gateway buffers LLM requests up to **2 MiB** (`DEFAULT_BUFFER_LIMIT`) and rejects
bigger ones. The transformation adds no limit of its own. #11's retry replay is still 64 KiB.

**Remove it** when a pinned agentgateway release stops forwarding the two keys to Gemini.
Delete the two `transformations` blocks, run e2e, and `#65 AC1` must stay green, since the mock
rejects the keys like Gemini does. No upstream issue was filed (owner decision on #65).

## Groq reasoning_content (#67)

Groq's gpt-oss models are reasoning models. The gateway hands their reasoning to the client as
`reasoning_content`, which agentgateway v1.7.0 adds to the OpenAI message type
(`crates/llm/src/types/completions.rs`). OpenCode keeps it on the assistant message and sends it
back on the next turn. Groq's API then rejects the request: `'messages.2' : for 'role:assistant'
… property 'reasoning_content' is unsupported`. The first turn always worked, so only multi-turn
OpenCode chats on `fast`/`judge` broke.

**Workaround:** the three Groq models carry `policies.transformations` on `messages`:
`llmRequest.messages.map(m, m.filterKeys(k, k != "reasoning_content"))`. It drops that one key
from every message and keeps content, tool calls and everything else. It's structural, using
`filterKeys` from v1.7.0's CEL, so there's no regex. Groq doesn't need the old reasoning back.
- Gemini models are unaffected: their conversion rebuilds the messages from scratch
  (`crates/llm/src/conversion/vertex_gemini.rs`), and the #65 checks stay green.
- If the expression ever errors, the gateway drops `messages` entirely, so Groq answers 400. It
  fails loudly and never leaks the field. OpenAI-format messages are always objects, so this
  shouldn't happen.
- The OpenRouter tier (last in every chain) gets the field unchanged. Whether it accepts it is
  untested.

**Remove it** if agentgateway stops forwarding `reasoning_content` to OpenAI-style providers, or
Groq starts accepting it. Delete the three blocks and run e2e. `#67 AC1` must stay green, because
the mock rejects the field like Groq does.

## Gemini trailing assistant message (#130)

When an OpenCode agent reaches its `steps` limit, OpenCode 1.19.5 ends the request with an
assistant message holding `MAX_STEPS_PROMPT` ("CRITICAL - MAXIMUM STEPS REACHED … Respond with
text only", `packages/opencode/src/session/prompt.ts`). v1.7.0 converts it to a trailing `model`
turn, and Gemini rejects a conversation that ends on the model's side, so the user got the
provider's 400 instead of a summary (seen in the #118 verify). Groq and OpenRouter accept it.

**Workaround:** the two Gemini models carry a second transformation, on `messages`: if the last
message has `role: assistant`, it is re-sent as `role: user` (`m.merge({"role": "user"})`), so
Gemini gets the instruction as the last user turn and answers in text. Nothing else changes.
- v1.7.0's CEL has no list slicing and no index in `map`, so the last message is matched by
  value: an earlier assistant message identical to it in every field would be re-sent as `user`
  too. OpenCode's max-steps message is never stored, so this doesn't happen in practice.
- The Gemini conversion merges it with a preceding `user` message into one turn.
- A trailing assistant message with `tool_calls` would be re-sent as `user` too. No client sends
  one (tool calls need tool replies after them), so it isn't handled separately.
- `fast` and `judge` (Groq first) are unchanged: their Gemini tiers carry the fix, their Groq
  tiers get the message as `assistant`.

**Remove it** if agentgateway handles a trailing assistant message for Gemini itself, or OpenCode
stops sending one. Delete the two `messages` blocks and run e2e: `#130 AC2` must stay green,
because the mock rejects a trailing `model` turn like Gemini does.

## Tracing (#14)

`manifests/tracing.yaml`: AgentgatewayPolicy `lab-gateway-tracing` on Gateway `lab-gateway` sets
`frontend.tracing` → `otel-collector.observability:4317` (OTLP gRPC), `randomSampling: "true"`
(100%, owner decision). A request whose `traceparent` is sampled (`-01`) is traced through
`clientSampling` (default 100%); `randomSampling` covers requests without one, such as OpenCode's.
v1.7.0 puts prompt or reply text into spans only through CEL attributes in `attributes.add`
(`llm.prompt`, `llm.completion`); we add none of those, so the spans are metadata only (ADR 0014).
The one added attribute is `enduser.pseudo.id: jwt.sub` (#183, OTel's name for a pseudonymous user
id): the caller's Keycloak user UUID on listener `http`, never the username, email or name. Who it
is resolves only in Keycloak (admin console → Users → search by ID). On listener `chat` there's no
JWT, the CEL fails and the attribute is left out.
Two default attributes are removed with `attributes.remove` (#114):
- `mcp.error.message`, the MCP upstream's JSON-RPC error text, which can echo the tool's
  arguments (`platform/rovo-mcp` smoke AC6);
- `mcp.resource.uri`, which the client chooses on `resources/read` and which can carry query text.
MCP spans keep `mcp.method.name`, `gen_ai.tool.name`, `mcp.target` and
`mcp.session.id`.

**ReferenceGrant (ADR 0015).** The policy names a Service in another namespace, so
`observability` holds ReferenceGrant `agentgateway-tracing` (AgentgatewayPolicy in `platform` →
Service `otel-collector`, nothing else). v1.7.0 ignores grants for policies in its default mode
`route`, although the CRD says they're required. The controller therefore runs with
`AGW_BACKEND_REF_GRANT_MODE=route-and-policy` (`values.yaml`). Without the grant, the proxy
**silently** sends no spans: the policy still shows `Accepted=True`. Check for a trace, not the
status. Every later cross-namespace policy ref (Phase 5 JWKS in `identity`) needs its own grant.

**What v1.7.0 emits** (seen in e2e, matches `crates/agentgateway/src/telemetry/log.rs`):
- Resource: `service.name=lab-gateway`, `service.namespace=platform`, `service.version=1.7.0`, pod name and IP.
- One server span per request, `POST /v1/chat/completions`, with:

| Attribute | Example | Note |
|---|---|---|
| `agw.ai.original_model` | `coder` | the **alias** the client asked for |
| `gen_ai.request.model` | `gemini-3.6-flash` | the **provider model** that served it, after failover; not the alias, as the OTel GenAI convention would suggest |
| `gen_ai.response.model` | `gemini-3.6-flash` | what the provider reports (the e2e mock reports the concrete model name) |
| `gen_ai.provider.name` | `gcp.gemini`, `groq` | |
| `gen_ai.operation.name` | `chat` | |
| `gen_ai.usage.input_tokens` / `output_tokens` | `3` / `2` | |
| `gen_ai.request.max_tokens` | `64` | when the client sets it |
| `agw.ai.usage.cost.*` | `0.00000975` | estimated cost from the model catalog |
| `http.status_code`, `duration`, `client.address`, `route`, `gateway` | `200`, `2ms`, pod IP | `client.address` is a pod IP or the node (laptop) |
| `enduser.pseudo.id` | `3f1c…-…` (UUID) | the token's `sub`, listener `http` only (#183); also on MCP spans |

- One client span per upstream attempt (`agentgateway.outbound.subtype=Llm`, `http.path`,
  `http.status`). A failover shows up as a 429 child, then a 200 child. `http.path` is recorded,
  which is safe because the keys travel in headers (Gemini `x-goog-api-key`). A provider with
  `?key=` in the URL would leak it into spans, and smoke AC4 checks that the fake key never shows up.

To find a request in Grafana: search Tempo for `service.name = lab-gateway`, then filter on
`agw.ai.original_model`, `gen_ai.request.model` or `enduser.pseudo.id` (one user's calls). If
the collector is down, the proxy drops the spans and requests are not affected.

## Metrics (#71)

The proxy serves Prometheus metrics on its pod port `metrics` 15020 (`/metrics`). The
controller's Service `lab-gateway` exposes only the listener (80), so `manifests/metrics.yaml`
adds ClusterIP Service `lab-gateway-metrics` on 15020 with the proxy's selector. The OTel
collector scrapes it every 30 s as a static target (`platform/observability/values.yaml`) and
exports the points to Grafana Cloud. The proxy admits 15020 only from the collector
(`lab.ai/otel-collector=true` in `observability`).

**What v1.7.0 emits** (seen in e2e). A series appears only after its first request:

| Metric | Labels that matter | Use |
|---|---|---|
| `agentgateway_requests_total` | `backend="platform/coder"` (the **alias**), `status`, `reason` | requests and error rate per alias |
| `agentgateway_gen_ai_client_token_usage` (histogram) | `gen_ai_request_model` (the **provider model**, after failover), `gen_ai_token_type` (`input`/`output`), `gen_ai_system` | tokens per model |
| `agentgateway_gen_ai_server_request_duration` (histogram, s) | `gen_ai_request_model`, `gen_ai_system`, `error_type="_OTHER"` on failures | latency per model |
| `agentgateway_gen_ai_client_cost_usd_total` | `gen_ai_request_model` | estimated cost from the model catalog |
| `agentgateway_request_duration_seconds` (`_sum`, `_count`) | `backend`, `status` | average latency per alias |

Like on spans, the alias and the provider model sit on different series: `backend` on the HTTP
metrics, `gen_ai_request_model` on the `gen_ai` ones. Tokens per alias need a user or alias
label, which waits for Phase 5 (custom labels are out of scope for #71).

**Cardinality (AC4).** The collector drops whole metric names in `metric_relabel_configs`: the HTTP
latency buckets (backend × status × 15 buckets, the largest set), the proxy-internal processing and
upstream buckets, and `process_*`/`tokio_*`. `_sum` and `_count` stay. After a full e2e smoke run:
582 samples on `/metrics`, 347 kept. Smoke fails above 1000. Grafana Cloud free allows 10k series
in total.

Grafana query (Explore → `grafanacloud-<stack>-prom`), tokens per model over the last hour:

```promql
sum by (gen_ai_request_model, gen_ai_token_type) (increase(agentgateway_gen_ai_client_token_usage_sum[1h]))
```

Checked in Grafana Cloud (#72): the query returns tokens per model as written. If a later
version renames a metric, search the metrics browser for `agentgateway_gen_ai`.

## Authentication (#22, ADR 0024)

`manifests/auth.yaml`, two `AgentgatewayPolicy` objects, one per listener:

| Listener | Port | Who | Credential |
|---|---|---|---|
| `http` | 80 | laptop (`lab proxy`), platform pods with `lab.ai/gateway-client` | realm `contoso` access token (Strict JWT) |
| `chat` | 8080 | Open WebUI only (`lab.ai/gateway-chat-client` in `agents`) | key from Secret `lab-gateway-chat-key` |

- **JWT:** issuer `https://auth.lab.xmunoz.dev/realms/contoso`, audience `lab-gateway`. The
  **controller** (not the proxy) fetches `/realms/contoso/protocol/openid-connect/certs` from
  Service `identity/keycloak:8080`, caches it 5 min and pushes the keys to the proxy over xDS. It
  needs ReferenceGrant `agentgateway-jwks` (`platform/keycloak`), label
  `lab.ai/keycloak-client` (`values.yaml`) and the egress rule in `agentgateway-controller`.
  Until the keys arrive, every `http` request is 401 (fails closed).
- v1.7.0 accepts tokens up to 60 s past `exp` (library default leeway); the proxy removes the
  validated token before calling a provider or Rovo.
- Unknown paths still return 404 before auth (the policy runs after routing).
- Check by hand: `lab login`, then `lab proxy`; without the proxy `curl localhost:8080/v1/models`
  returns 401.

## Laptop access (#51)

Service `lab-gateway-nodeport` (`manifests/nodeport.yaml`) is a NodePort `30080` on the proxy's
port 80. k3s runs kube-proxy with `nodeport-addresses=127.0.0.1/32` (`deploy/k3s-config.sh`, run
by `deploy/bootstrap-vm.sh`; `scripts/e2e.sh` passes the same arg to k3d), so every NodePort
answers on the VM's loopback only. ufw can't do this job: kube-proxy rewrites NodePort traffic
before ufw's INPUT chain sees it (ADR 0012). The laptop reaches the gateway with
`ssh -N -L 8080:127.0.0.1:30080 <you>@<vm>`; `clients/opencode/README.md` has the full setup.

k3s v1.36 runs kube-proxy in **iptables** mode (`--proxy-mode=iptables`), which supports
localhost NodePorts (it sets `route_localnet=1`); nftables mode doesn't. Re-check on k3s upgrades.

kube-proxy masquerades the tunnelled request, so the proxy sees the node's cni0 address
`10.42.0.1`. Policy `lab-gateway-nodeport` allows exactly that to port 80. Kubernetes always
admits traffic from a pod's own node, so on this single node the policy states the path rather
than gating it. The real boundary is the loopback bind plus SSH. Flux applies the NodePort from
`main` whatever the node args (#139). On the VM, `bootstrap-vm.sh` (`k3s-config.sh`) sets the
arg; in e2e, `install.sh` and smoke check it (`check-nodeports.sh`, #51 AC4).

## Install
Deps: `infra/k3s`, `platform/agentgateway-crds` (Gateway API + agentgateway CRDs),
`platform/observability` (the collector the traces go to, #14).

**Flux applies it** (#139, ADR 0021). `flux/sync.yaml` is Kustomization `agentgateway`
(`dependsOn` = deps, `deletionPolicy: Orphan`). Its path `flux/release/` holds:

- `manifests/`: NetworkPolicies, `AgentgatewayParameters lab-gateway`, `Gateway lab-gateway`,
  the models, the NodePort;
- OCIRepository `agentgateway-chart` (`oci://cr.agentgateway.dev/charts/agentgateway` v1.7.0);
- HelmRelease `agentgateway`: release `agentgateway` in `platform` (adopted), rollback on a
  failed upgrade, drift detection on, values from ConfigMap `agentgateway-values` (`values.yaml`).

The controller creates the proxy Deployment `lab-gateway` and the GatewayClass status at
runtime, so they are in no Flux inventory, and `wait: true` checks only the inventory. So this
Kustomization has `wait: false` plus explicit `healthChecks`: HelmRelease `agentgateway`,
GatewayClass `agentgateway` Accepted, Gateway `lab-gateway` Programmed (both through
`healthCheckExprs`; kstatus reads neither condition), Deployment `lab-gateway` Available. These
replace `install.sh`'s waits. Dependents (`rovo-mcp`) wait for it to be Ready.

On the VM, `lab-root` applies it from `main` and its `install.sh` runs on k3d only. `install.sh`
(k3d):
1. e2e only: apply `e2e/` (fake Secrets, mock provider, helper policies), wait for the mock.
2. `check-secrets.sh platform`: stop with a pointer to #9 if a provider Secret is missing.
3. `check-nodeports.sh`: stop with a pointer to #52 unless every node's `k3s.io/node-args`
   carries kube-proxy `nodeport-addresses=127.0.0.1/32`. Without that arg, the NodePort would
   answer on the public IP.
4. Apply `flux/e2e/` and wait until Kustomization `agentgateway` is Ready at the pushed
   revision. The e2e overlay reads OCIRepository `lab`, pulls the chart from the k3d registry and
   points each concrete model's `baseURL` at the mock (`spec.patches`).

On the VM Flux applies whatever the Secrets and node args are. In e2e, smoke runs both checks with
the same messages (#139 AC5), and #51 AC4 proves the NodePort refuses every non-loopback address.

Key settings:
- `rbac.gatewayNamespaces: [platform]`: the controller writes only in `platform` (it still reads
  Secrets/ConfigMaps cluster-wide via the chart's ClusterRole; discovery is limited to the lab
  namespaces).
- Proxy: `AgentgatewayParameters` sets its resources, a **ClusterIP** Service (the default is
  LoadBalancer, and k3s ServiceLB would open host :80 ahead of ufw) and `enableIpv6: false` (k3s
  is IPv4-only; with IPv6 on, the proxy crashes where the kernel has none). `rawConfig` isn't
  validated: a wrong key crash-loops the proxy.
- `controller.extraEnv.AGW_BACKEND_REF_GRANT_MODE: route-and-policy`: cross-namespace policy
  refs need a ReferenceGrant in the target namespace (#14, ADR 0015).
- Objects the controller creates in `platform`: Deployment/Service/ServiceAccount `lab-gateway`,
  Secrets `kgateway-xds-cert`, `lab-gateway-xds-ca`, `lab-gateway-session-key`.

**Network** (`manifests/network-policies.yaml`, on top of default-deny):

| From | To | Port |
|---|---|---|
| controller | API server (node IP: kube-router matches after DNAT, so 6443 to `0.0.0.0/0`, not 443) | 6443 |
| proxy (`gateway-class-name=agentgateway`) | controller (xDS, TLS + SA token) | 9978 |
| proxy | public IPs: `0.0.0.0/0` except private, CGNAT, link-local, loopback (providers) | 443 |
| proxy | OTel collector in `observability` (traces; the collector admits the proxy on 4317 only, #14) | 4317 |
| `lab.ai/gateway-client: "true"` pods in `platform` and `agents` (#88) | proxy (pod port; Service port 80) | 80 |
| the node (cni0 `10.42.0.1`: SSH tunnel → `127.0.0.1:30080`) | proxy | 80 |

Gateway-only egress (ADR 0012): for model traffic only the proxy leaves the cluster, and only to
public 443. Two other pods have public-443 egress for their own job: the OTel collector (Grafana
Cloud, #13) and SearXNG (web search, ADR 0018).
NetworkPolicies can't match hostnames, so a compromised proxy could reach any public HTTPS host.

## Verify
`smoke.sh` (#10 AC2–AC8): GatewayClass Accepted; Gateway Programmed **and** proxy Deployment
Available (Programmed alone was seen during a proxy crash loop); nothing in `agentgateway-system`;
controller can create Deployments in `platform`, not in `tools`; requests/limits on every
container, proxy's from `AgentgatewayParameters`, total ≤ 512Mi; images exactly `v1.7.0`;
settled probe pods prove the API-server and xDS paths and that other pods (in `platform` and
`tools`) are blocked, with the listener answering through the API-server service proxy as control;
a second `install.sh` changes no generation or pod UID (e2e only, so smoke stays read-only on
the VM). The `tools` → proxy check would pass on default-deny alone; the "other platform pods
reach neither" check is the one proving these policies are selective.

`#50` checks: models' spec and status, `/v1/models`, the README table; each alias returns 200
with content (e2e: the mock's reply names the concrete model; VM: the real providers, 3 small
requests per deploy, retried on 429/5xx); concrete and unknown model names get 4xx; an unlabelled
pod can't connect, and in e2e neither can a pod whose own egress allows the proxy (that one proves
the ingress rule; the first passes on default-deny alone); a proxy-labelled probe reaches
`1.1.1.1:443` and, in e2e, not a private pod IP on 443 (with a control pod that can); an
unlabelled pod can't reach `1.1.1.1:443`; e2e models differ from the VM only in `baseURL`;
`check-secrets.sh` fails for `tools` with a pointer to #9 and runs before any apply. The checks
that need the e2e helper policies (selective ingress, private-IP egress) SKIP on the VM, which
runs the same proxy policy. `smoke.sh` parses JSON with `python3` (present on Ubuntu images).

`#11` checks:
- **AC1:** each alias's chain shape: ≥ 3 priorities, a provider other than priority 0's, OpenRouter `:free` alone at the end. The README row matches.
- **AC2:** every model's health condition and an eviction of ≥ 30 s.
- **AC3/AC4/AC6 (e2e):**
  - `touch /tmp/429-gemini-flash` in the mock (nginx returns 429 with `Retry-After: 1`).
  - 10× `coder` must all return 200 from `gemini-flash-lite`, the first one included (the retry). The mock's log proves the 429 happened.
  - After `rm`, `coder` is back on `gemini-flash` no sooner than 25 s, so the eviction wasn't shortened by `Retry-After`.
  - A 70 KB request that hits the 429 returns it: the known limit.
- **AC5:** the access log names alias, provider and model for each alias. On the VM it runs after the #50 calls.
- On the VM, AC3/AC4/AC6 SKIP: smoke never calls OpenRouter directly.

`#65` checks:
- **Control (e2e):** the mock (`e2e/mock.js`, njs in the same nginx image) rejects `exclusiveMinimum` with Gemini's 400 and accepts the same tool without it.
- **AC1:**
  - only the Gemini models carry the transformation;
  - `coder` with a `get_page` tool (`exclusiveMinimum: 0`, `exclusiveMaximum: 100`) returns a tool call, and the mock logs no 400;
  - with `gemini-flash` at 429, the call is served by `gemini-flash-lite`.
- **AC2:**
  - the second turn, echoing the id, returns 200;
  - control: the id without its `__thought__` part gets 400 `thought_signature`.
- **AC3 (e2e):** `fast` still receives `exclusiveMinimum`; message text containing it reaches Gemini unchanged.
- **AC4 (e2e):** a 150 KB tool request works.
- **AC5:** this section exists.
- **VM:** 2 real Gemini calls (AC1, AC2).

`#67` checks:
- **Control (e2e):** the mock rejects `reasoning_content` on Groq paths with Groq's 400.
- **AC1:** a second turn with `reasoning_content` on `fast` and `judge` returns 200 (VM: `fast` only, 1 call).
- **AC2:** only the Groq models carry the `messages` transformation; content and tool calls reach Groq intact (e2e).
- **AC4:** the README section exists.

`#130` checks:
- **Control (e2e):** the Gemini mock rejects `contents` ending with a `model` turn (400).
- **AC2:** `coder` with `[user, assistant]` returns 200; in e2e the mock shows the max-steps text
  arrived as the last user turn. The Gemini models carry transformations on `tools messages`.
- **AC3 (e2e):** `fast` still delivers the trailing message to Groq as `assistant`.
- **VM:** 1 real Gemini call (AC2).

`#14` checks:
- **AC1:** the policy's target, backend, protocol and sampling; Accepted. The only ReferenceGrant in `observability` has exactly that `from`/`to`. The controller env is `route-and-policy`. In e2e: delete the grant, send a traced request, and no trace appears. Restore the grant, and traces arrive again (that's the control).
- **AC2:** `lab-gateway-proxy` egress ports are exactly 9978, 443, 4317. A proxy-labelled probe opens 4317 but not 4318. The collector's rule for the proxy is 4317 only.
- **AC3 (e2e):** `coder` with our own `traceparent`. The trace's one LLM span has service `lab-gateway`, our span as parent, `agw.ai.original_model=coder`, `gen_ai.provider.name=gcp.gemini`, `gen_ai.request.model` = the provider model of the concrete model named in the reply (#11 may have evicted `gemini-flash`), tokens 3/2 from the mock, and a duration.
- **AC4 (e2e):** the prompt's random canary, the reply text and the fake Gemini key appear nowhere in that trace's JSON (tags, events, process). If AC3 found no trace, this SKIPs.
- **AC5 (e2e):** with the mock at 429 on `groq-gpt-oss-20b`, `fast` returns 200 from `groq-qwen-27b`. The span says `gen_ai.request.model=qwen/qwen3.8-27b`, and its attempts are 429, then 200. The control is `fast` served by `groq-gpt-oss-20b` beforehand.
- **AC6 (VM and e2e):** one `fast` request without `traceparent` (so `randomSampling` applies). The collector's `otelcol_exporter_sent_spans{exporter="otlp_http/grafana"}` rises and `send_failed_spans` doesn't. On the VM that is one real Groq call per run.

`#71` checks:
- **AC1:** the collector's live config (`helm get values`): one scrape job `agentgateway`, 30 s, static target `lab-gateway-metrics.platform.svc.cluster.local:15020`, no `*_sd_configs`, in the `metrics` pipeline. The Service is ClusterIP 15020, and the proxy pods are its endpoints.
- **AC2:** one `coder` request raises `agentgateway_requests_total{backend="platform/coder"}` and the token-usage count of a `gen_ai_request_model` (in e2e, the one named in the mock's reply). Smoke reads the proxy's `/metrics` through the API server's pod proxy. Then, within 80 s, `otelcol_receiver_accepted_metric_points{receiver="prometheus"}` rises.
- **AC3:** `otelcol_exporter_sent_metric_points` of `debug` (e2e) or `otlp_http/grafana` (VM) rises, and `send_failed_metric_points` doesn't.
- **AC4:** the samples on `/metrics` minus the names the live drop rules remove must be ≤ 1000. Only `__name__` drop rules are allowed, so the count is exact. It's a snapshot after one run's traffic: new `status`/`reason` values add series later, so watch the count in Grafana too.
- **AC5:** the proxy's 15020 ingress names the collector only, and the collector's egress names the proxy. An unlabelled pod gets CLOSED; in e2e so does a pod whose own egress allows 15020. The control is the scrape in AC2. On the VM only the unlabelled-pod probe runs, and default-deny egress alone already blocks it; the e2e probe is the one that proves the proxy's ingress rule.

`#51` checks run from a `hostNetwork` curl pod in `kube-system` (the node's network namespace,
where sshd lands the tunnel; the lab namespaces' `baseline` Pod Security forbids hostNetwork).
It runs as non-root with no capabilities. The checks: Service `lab-gateway-nodeport` is
NodePort 30080 → port 80, with the proxy Service's selector and the proxy pods as its only
endpoints; the policy's shape; `127.0.0.1:30080` answers `model: fast` with 200; and, with that
as control, every InternalIP of the node refuses :30080 (curl exit 7). The VM has two, a public
IPv4 and a public IPv6. AC1's config file logic is tested in `scripts/tests/run.sh`.

**e2e stand-in** (`e2e/`): `llm-mock` (nginx with fixed OpenAI and Gemini replies, 401 unless the
key contains `fake`), fake Secrets with the real names, and helper policies (proxy → mock, a
private 443 target and its control). `flux/e2e` patches only `baseURL` of the concrete models,
so providers, Secrets and aliases are exactly what the VM runs.

```bash
kubectl -n platform get gateway lab-gateway   # PROGRAMMED True
kubectl -n platform get pods                  # agentgateway-…, lab-gateway-… Running
```

## Resources
| Container | Requests | Limits | Idle (k3d) |
|---|---|---|---|
| controller | 50m / 64Mi | 500m / 192Mi | ~31Mi |
| proxy | 50m / 64Mi | 500m / 256Mi | ~9Mi |
| llm-mock (e2e only) | 10m / 16Mi | 100m / 32Mi | ~3Mi |

448Mi of the 1536Mi `platform` quota on the VM; a proxy rollout briefly adds 256Mi. Re-size from
`kubectl top` on the VM once models carry real traffic.

## Secrets
Created by the owner on the VM (#9, #170), referenced by name from `manifests/`. Values never
go in Git; `check-secrets.sh` prints names only.

| Secret (ns `platform`) | Key | Used by |
|---|---|---|
| `llm-groq` | `Authorization` | `groq-gpt-oss-20b`, `groq-gpt-oss-120b`, `groq-qwen-27b` |
| `llm-gemini` | `Authorization` | `gemini-flash`, `gemini-flash-lite` |
| `llm-openrouter` | `Authorization` | `openrouter-gemma` |
| `lab-gateway-chat-key` | `key` | listener `chat` (`lab-gateway-chat-key` policy); same value in `agents` for Open WebUI. v1.7.0 treats every key of this Secret as a valid API key, untrimmed: exactly one key, created with `--from-literal` (#170) |

## Docs (pinned version)
agentgateway 1.7.x: https://agentgateway.dev/docs/kubernetes/latest/ (install/helm,
install/advanced, setup/gateway, setup/customize, reference/api-kubespec/parameters,
llm/models/about, llm/models/serve, llm/models/virtual,
observability/traces/setup, observability/traces/attribute-reference; for #80
setup/listeners/https, traffic-management/redirect/https). Source for #14:
`crates/agentgateway/src/telemetry/{log,trc}.rs`, `controller/api/settings/settings.go`
(`BackendRefGrantMode`) at tag v1.7.0.
`AgentgatewayParameters` is `v1alpha1` with no kubeconform schema: e2e is the real check; read
the docs before every upgrade.
