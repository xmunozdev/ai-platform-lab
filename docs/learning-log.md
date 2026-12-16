# Learning log

One short entry per closed phase: what I learned and the enterprise takeaway.

## Phase 0 — Foundations (2026-11-01)
- **Hub and spoke:** the hub owns the global parts (authentication, available models,
  permissions, guardrails); spokes build agents and data sets on top, so the platform team
  isn't a bottleneck.
- agentgateway is the front door for tools (MCP) too. Identity always comes from the token.
  Three authorization levels: tool visibility, per-call check (gateway), data filter (server).
- OBO: the gateway swaps my token for a narrower one scoped to one server. Unattended agents use
  their own identity, so traces show the agent and it never borrows my rights.
- Defense in depth: the gateway hides and blocks, the server still filters.
- On GitHub Free private repos, branch protection isn't enforced: a gate you can bypass is a
  workflow, not a control.

## Phase 1 — Cluster (2026-11-08)
- Quotas, LimitRanges, Pod Security and NetworkPolicies are enforced by the API server/node:
  workloads can't opt out. Policies are additive allow-lists; cross-namespace needs both sides.
- A new pod is unfiltered for a moment before the policy controller programs it.
- Server-side apply field managers: two writers sharing one can delete each other's fields.
- **Takeaway:** this is the landing zone each spoke inherits; zero-trust networking limits what
  a prompt-injected agent can reach.

## Phase 2 — Model gateway (2026-11-09)
- Aliases decouple clients from vendors; keys and egress live only at the gateway.
- Failover = eviction + retry + a test double that returns 429 on demand.
- NodePorts bypass ufw; binding them to loopback is the real control.
- agentgateway's code and docs disagree (`Retry-After`, 64 KiB replay, Gemini schemas, Groq
  `reasoning_content`): read the pinned source. "Curl works" isn't "the client works".
- **Takeaway:** publish aliases, pool capacity with failover, normalize vendor quirks once at
  the gateway, and give every workaround a removal condition.

## Phase 3 — Observability (2026-11-10)
- One collector in front of the vendor: producers speak OTLP, only it holds the token.
- "No prompt text" must be tested (canary in prompt and reply), not assumed.
- Missing ReferenceGrant = no spans while the policy still says Accepted: check effects, not status.
- Budget cardinality from day one.
- **Takeaway:** trace every model call at the hub with GenAI attributes and no content by
  default (GDPR, AI Act logging).

## Phase 4 — Tools and fake knowledge (2026-11-13)
- Read-only is a stack (gateway allowlist, token scopes, agent file); only the gateway is a
  runtime control.
- A connector has a credential (Secret) and a tenant (`cloudId`); neither belongs in a prompt.
- The first verify failed on token scopes and a missing site: read the real errors before
  blaming the agent. OpenCode's max-steps message broke Gemini (found in OpenCode's source).
- **Takeaway:** connectors are platform-held, least-privilege service credentials behind one
  MCP gateway that enforces the allowlist and binds the tenant. Shared identity is the honest
  interim until per-user OBO.

## Phase 6 — MCP gateway (2026-12-05)
- Three authorization levels, each tested with a denial: the gateway hides and blocks tools by
  role (CEL), token exchange narrows the token to one server, the server filters by subject.
- The chat calls `/mcp` as the signed-in user: per-user traces come free, and an ended session
  must stop tool calls (it does, within the token's refresh window).
- Web search as a gateway tool: one egress path, traced per user, results labelled untrusted;
  `web_fetch` refuses private addresses and redirects into the cluster (SSRF).
- Counting gateway spans miscounts tool calls when the gateway retries: count at the client.
- Live web evals drift; stand-in pages (a public gist) keep the disagreement and injection
  cases deterministic.
- **Takeaway:** tools sit behind the same front door as models, with the user's identity carried
  end to end and enforced at the gateway and again at the server.

## Phase 9 — Evals and governance (open)
- First AI inventory review: every agent kept its purpose, risk and oversight. Reading HR data
  by role isn't an employment decision, so the assistant is limited risk, not high; the
  unattended agent is human-on-the-loop (traces, budget, step cap), not in the loop. The review
  date expires after 180 days and `check.sh` enforces the next one.
- Judge calibration (2026-12-16): 27/30 (90%, target 85%) against my labels on 30 real answers,
  10 of them made subtly wrong; gpt-oss-120b 18/20, qwen3.8-27b 9/10. It caught every planted
  error. Misses: it fails extra facts not in the reference, a cited injected page even when the
  answer ignored it, and with no reference it trusts its own outdated knowledge ("Python 3.15
  doesn't exist"). Free tiers limit tokens per minute, so the judge waits and retries on 429.
- **Takeaway:** an LLM judge is a model too: measure it against human labels before it gates
  anything, and per answering model, because the alias fails over.
