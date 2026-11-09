# ADR 0013: The gateway absorbs provider quirks; accept agentgateway v1.7.0's failover limits

- **Status:** Accepted
- **Date:** 2026-11-09
- **Phase:** 2

## Context
Real OpenCode traffic (#12) broke where curl and smoke checks didn't:
- **Gemini** rejects `exclusiveMinimum`/`exclusiveMaximum` in tool schemas, but agentgateway's
  conversion forwards them (#65).
- **Groq** rejects the `reasoning_content` that OpenCode echoes back on later turns (#67).
- **Failover (#11)** has two v1.7.0 limits found in the source: a request body is only replayed
  up to 64 KiB, and `Retry-After` is ignored when an eviction duration is set (the docs say otherwise).

## Options considered
1. Fix it in each client (OpenCode config, plugins). Every client repeats the work, and some can't.
2. Switch providers or endpoints (e.g. Gemini's OpenAI-compatible API). That breaks Gemini 3's
   thought-signature round trip.
3. Fix it at the gateway with per-model `policies.transformations` (CEL), scoped to the provider
   that needs it, and proven by an e2e mock that rejects exactly what the real provider rejects.
4. Wait for upstream. Phase 2 stays blocked.

## Decision
Option 3. A provider quirk is fixed once, at the gateway, on that provider's models only. Each
workaround is documented with the upstream code it compensates for and when to remove it. The
#11 limits are accepted and documented rather than worked around (owner decisions on #11). No
upstream issues are filed (owner decision on #65).

## Consequences
- Clients stay provider-neutral: OpenCode only knows aliases.
- On every agentgateway upgrade, check the workarounds: delete one and its e2e check must stay
  green.
- Mocks must be strict, or a fix can pass e2e and fail on the real provider. Tests only catch what
  the stand-in models.
- Groq's free 8K tokens/minute can't carry OpenCode's prompt: `coder` (Gemini) is the OpenCode
  model; `fast`/`judge` serve small requests and evals.

## Enterprise takeaway
This is APIM's per-backend request policies: the hub normalizes vendor differences, so a spoke
never codes against one vendor's quirks. Pin versions, read the source, and keep a removal
condition next to every workaround.
