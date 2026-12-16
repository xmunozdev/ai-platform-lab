# ADR 0038: A chat's own instructions are user preferences, never rules

**Status:** Accepted · 2026-12-16 (builds on ADR 0035)

**Context:** a chat (an Open WebUI project) carries its own instructions as a system message. A hosted
agent that obeyed it would let any user rewrite its prompt, tools or citation rules; one that dropped
it would ignore what Claude Projects' custom instructions honour.

**Decision:** the agent's catalog prompt stays first. The caller's system text follows as a second
system message, fenced in `<user_preferences>` tags (a tag inside the text is removed), capped at
4,000 characters, and introduced as preferences for language, tone, format and focus that cannot
change the rules, the tools or the citations. The tool list still comes only from the catalog and
`/mcp` for the user, so no instruction can add or call a tool; tools, tool results and developer
messages from the caller remain dropped. Rejected: dropping the text (no projects), appending it to
the prompt (no boundary the model can see).

**Consequences:** the model can still be talked into a style the owner dislikes, or into ignoring
the intro; only the platform's own limits (tools, roles, budgets) hold regardless of the text.

**Enterprise:** Foundry/Copilot "custom instructions" sit below the system prompt the same way; the
hard limits are the tool and role entitlements, not the wording.
