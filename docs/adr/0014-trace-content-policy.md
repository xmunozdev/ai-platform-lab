# ADR 0014: Traces carry metadata only

**Status:** Accepted · 2026-11-09

**Context:** every model call is traced to Grafana Cloud (SaaS); the lab rehearses GDPR/AI Act.

**Decision:** spans and metrics never contain prompt, completion, tool-argument or result text.
They carry alias, provider model, tokens, latency, status; from Phase 5 only the pseudonymous
`sub`. 100% sampling. A smoke canary proves no content reaches a trace.

**Consequences:** debug bad answers from client history, not traces. Evals keep their own data.
Content capture would need a new ADR, its own store, access control and short retention.
Metric labels carry one caller id only: `caller` on the gateway's metrics, an agent's `agent-*`
role or else the pseudonymous `sub`, for token use and cost per caller (hub portal); never a
username, email or name.

**Enterprise:** telemetry is data processing under GDPR: metadata by default; prompt logging
only as a separate, justified store with a DPIA.
