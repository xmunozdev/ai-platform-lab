# ADR 0041: A hosted agent calls another as a tool, as the same user

**Status:** Accepted · 2026-12-17 (amends ADR 0039; the accepted risk: ADR 0048)

**Context:** agents that combine (a general assistant handing a coding question to the coding agent) must not
widen anyone's access: the callee's role rule, budget and audit records have to apply to the person asking.

**Decision:** an inventory entry's `agents: [<hosted agent>]` gives the runtime a tool `ask_<agent>(query)`.
The call is an ordinary model call to that agent on lab-gateway's listener `http` with the user's exchanged
token, so the gateway exchanges it for the callee's audience, the callee applies its `role` (403) and every
call is recorded under the user's `sub`. A 401/403 becomes the tool result "Not available to you". One level
only: the catalog rejects a callee that itself lists `agents` (no loops), a non-hosted callee and itself.
`agent_tools: {"<agent>": false}` switches it off like an MCP server. Rejected: calling the callee's Service
directly (skips the gateway's exchange, budget and audit); routing by intent (a later phase).

**Consequences:** the caller reaches the callee's tools: contoso-assistant (HR, Jira, web) can now ask contoso-coder,
which can open `coder/` PRs for a developer user (never merge). Accepted risk, owner to confirm: an instruction
planted in a page or issue could make the assistant ask the coder to write something it read; only the prompts
defend, the user's role and the `coder/` branch rule still bound it. Not weighed in the agent's data class.
 the callee runs a full agent loop inside the caller's tool call, so the caller's 30 s
non-streamed limit applies to both; a slow callee makes the caller's answer a 504 unless streamed.

**Enterprise:** Foundry connected agents / Copilot Studio child agents, invoked with the user's identity.
