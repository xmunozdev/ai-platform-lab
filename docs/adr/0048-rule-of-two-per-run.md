# ADR 0048: A hosted-agent run never holds untrusted input, private data and egress

**Status:** Accepted · 2026-12-21 (replaces the accepted risk of ADR 0041)

**Context:** contoso-coder reads the user's private GitHub data and the public web, and can write and send
queries out: an instruction planted in a page could exfiltrate. Only the prompt defended.

**Decision:** Meta's Agents Rule of Two, enforced by the runtime per run. Every tool in `catalog/mcp/` carries
`flow`: `untrusted` or `private` (its result), `egress` (a write, or arguments sent outside); the catalog
rejects a tool without it. After an untrusted and a private result the model is offered no egress tool, and a call to
one is refused before `/mcp`. A sub-agent has the union of its tools' flags and starts from its caller's reads; so does a workflow's agent step.
Rejected: a rule at the gateway (it sees calls, not runs); a classifier (can itself be injected).

**Consequences:** "research, read my repo, open a PR" takes two questions. GitHub counts as private only, so a
planted issue is not covered. State is per run: an earlier answer in the chat is not counted. The answer
itself stays a way out: a link in it can carry data if the user opens it or the chat loads it as an image. Lifting the
restriction by approval is a later phase.

**Enterprise:** information-flow control for agents, like Purview labels deciding which connectors a
Copilot Studio agent may still use.
