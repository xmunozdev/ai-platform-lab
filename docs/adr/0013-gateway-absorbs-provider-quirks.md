# ADR 0013: The gateway absorbs provider quirks

**Status:** Accepted · 2026-11-09

**Context:** real OpenCode traffic broke: Gemini rejects `exclusiveMinimum` in tool schemas,
Groq rejects echoed `reasoning_content`. v1.7.0 failover replays ≤ 64 KiB and ignores
`Retry-After` with a fixed eviction.

**Decision:** fix each quirk once at the gateway with per-model CEL `transformations`, scoped
to the provider, proven by a strict e2e mock, documented with its removal condition. Accept the
failover limits. Rejected: per-client fixes, switching endpoints (breaks Gemini 3 thought
signatures), waiting for upstream.

**Consequences:** clients stay provider-neutral. Re-check workarounds on every upgrade. Mocks
must be as strict as the provider. Groq's 8K tok/min can't carry OpenCode: use `coder`.

**Enterprise:** APIM per-backend policies; spokes never code against vendor quirks.
