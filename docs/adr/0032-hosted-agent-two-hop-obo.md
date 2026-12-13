# ADR 0032: The hosted agent acts as the user through two-hop OBO

**Status:** Accepted · 2026-12-13 (builds on ADRs 0025, 0027, 0031)

**Context:** `contoso-assistant` ran only inside the touchpoints (OpenCode's agent file, the web
chat's prepended prompt). A server-side agent called by name must keep the user's identity for
models, budgets, traces and per-user tool rules, and must not trust the caller's prompt or tools.

**Decision:** `platform/contoso-assistant` (`agents`) serves `/v1/chat/completions` and accepts
only the user's token issued for it (`aud: contoso-assistant`). It exchanges that token at
Keycloak (RFC 8693, its confidential client) for the user's `aud: lab-gateway,
lab-gateway-exchange` token and calls model `coder` and `/mcp` on listener `http` with it; the
gateway's own exchange then reaches contoso-hr. Keycloak validates the subject token (signature,
expiry, this client in `aud`). Prompt and tools come from `catalog/` (`chat_prompt.py`); caller
system messages, tools and tool results are dropped; 8 tool calls end a run. Rejected: a
client-credentials agent identity (loses the user, like jira-digest) and forwarding the user's
gateway token (any holder could replay it at the gateway with another prompt).

**Consequences:** one user, one budget and one trace `sub` end to end; tool rules stay at the
gateway. Two exchanges per run (Keycloak on the path); no `act` claim, so traces can't tell the
agent from the user apart from `azp`. The VM's realm is changed by the owner, not the file.

**Enterprise:** a Foundry agent with OBO: Entra issues a token for the agent's app registration,
the agent redeems it on-behalf-of for the downstream API (APIM), whose policies see the user.
