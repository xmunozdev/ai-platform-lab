# ADR 0050: One authored file per hosted agent

**Status:** Accepted · 2026-12-22 (amends ADRs 0035, 0046, 0047)

**Context:** a hosted agent was an OpenCode file, a prompt, an inventory entry and a line in `roles.yaml`: four
edits to add or review one agent.

**Decision:** `tenants/contoso/agents/<name>.yaml` holds everything authored: register fields, `groups` (who may
call it), model, tool-call cap, tools, skills, sub-agents and prompt. The generators write the rest, OpenCode's
agent file and model list too. `roles.yaml` keeps tools and workflows; `inventory.yaml` keeps kagent agents and
skills. The file decides who may call the agent, so it is a guarded path. Rejected: `groups` left in `roles.yaml`
(two files per agent); a CRD (a controller to run).

**Consequences:** a prompt edit now waits for the owner's `human-approved` too; a skill's text doesn't. The
portal's role form adds the role's groups to the files of the agents picked.

**Enterprise:** one agent manifest in an agent registry (Foundry agent definitions, Entra Agent ID entries).
