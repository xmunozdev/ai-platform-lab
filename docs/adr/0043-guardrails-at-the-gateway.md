# ADR 0043: Guardrails at the gateway: block high-risk data, mask the rest, withhold injections

**Status:** Accepted · 2026-12-17

**Context:** prompts and tool results (Jira, HR, web pages) go to free external providers, and a tool result
can carry instructions for the model. Every touchpoint and agent reaches providers only through lab-gateway.

**Decision:** each concrete model's `promptGuard` (v1.8.1 refuses policies on an alias) rejects cards, IBANs and
Spanish DNI/NIE (422) and masks phone numbers, in prompts, tool results and replies (replies rejected, since
Mask doesn't apply to streams). A request webhook (`platform/guardrails`, FailClosed) masks emails except work
domains, hides secrets in tool results (by name or shape; an assistant asked for a `.env` would else send its keys to
the provider and could search the web for them), and replaces a tool result that matches injection rules in Git with a placeholder, so the run goes on.
Rejected: a model-based classifier (provider calls per tool result, can itself be injected); reversible
pseudonyms (bigger webhook, a mapping per turn); FailOpen (crashing the webhook would disable the guard).

**Consequences:** a false positive rejects a turn or hides a result; rules change by PR. The webhook is on every
model call's path: if it's down, model calls get 503. Rules miss paraphrased injections; prompts stay the
second defence.

**Enterprise:** APIM with Azure AI Language PII and Content Safety Prompt Shields; Wonderful's gateway redaction.
