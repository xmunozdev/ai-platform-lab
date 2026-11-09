# ADR 0014: Traces carry metadata only, never prompt or response content

- **Status:** Accepted
- **Date:** 2026-11-09
- **Phase:** 3

## Context
Phase 3 traces every model call at the gateway and exports to Grafana Cloud free (SaaS, EU
region, 14-day retention). agentgateway v1.7.0 emits GenAI span attributes (model, provider,
tokens, latency) and adds prompt or response text only if a CEL attribute (`llm.prompt`, …) is
configured. The data is fake (ADR 0006), but the lab rehearses the work platform (GDPR, EU AI Act).

## Options considered
1. Metadata only: easy to defend, but a bad answer can't be replayed from the trace.
2. Metadata by default plus an opt-in capture switch: more to build and test, and it's easy to
   leave on by mistake.
3. Capture everything: easiest to debug, but it teaches the opposite of the default we need at work.

## Decision
Option 1 (owner, #15). Spans and metrics never contain prompt, completion, tool-argument or
tool-result text. They do carry the model alias, provider model, token counts, latency and status.
From Phase 5, the user identity on spans is the token's pseudonymous `sub` only, never a name or
email. Sampling is 100%, because lab volume is tiny. A smoke check sends a canary string and
proves it never reaches a trace.

## Consequences
- Debugging a bad answer needs the client's own history or a local re-run, not the trace.
- Evals (Phase 9) keep their own inputs and outputs in the repo, not in traces.
- Any later content capture needs a new ADR, its own store, restricted access and short retention.
- Metric labels stay low-cardinality: no user IDs.

## Enterprise takeaway
Telemetry is a data-processing activity under GDPR. The hub default is metadata only, with
pseudonymous IDs. Prompt logging, if any, is a separate and justified store, with access control,
retention and a DPIA. It is never a side effect of turning on tracing.
