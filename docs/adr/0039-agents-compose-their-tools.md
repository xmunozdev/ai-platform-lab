# ADR 0039: An agent composes its tools; servers don't list their agents

**Status:** Accepted · 2026-12-16 (amends ADR 0027)

**Context:** `catalog/mcp/*.yaml` listed `agents:` on every tool, so giving an agent a tool meant editing
the server's file, and an agent's tools were spread over several files.

**Decision:** an agent's tools are its `tools` in `catalog/inventory.yaml` (one place for hosted, OpenCode
and kagent agents): a server's `target` for all its tools, or `<target>:<tool>` for one. `catalog/mcp.py`
checks every name against `catalog/mcp/` and writes the same gateway rules, kagent `toolNames` and portal
data as before; roles and `azp` rules at the gateway are unchanged. Rejected: `tools:` in the agent's
front matter (`catalog/agents/*.md` are OpenCode's files, which sends unknown keys to the provider as model
options; a kagent agent has no such file).

**Consequences:** adding a tool to one agent changes one line and no other agent. An unknown server or tool,
or a stale generated file, fails `check.sh`. A skill's `tools` (its SKILL.md front matter) go to every agent that lists it in `skills`, with its text in the prompt; a tool the agent can never carry a role for fails `check.sh`.

**Enterprise:** an agent definition in Foundry or Copilot Studio lists its tools; the tool catalog doesn't
list its consumers.
