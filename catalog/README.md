# Catalog

Source of truth (in Git) for the building blocks agents use. Published to agentregistry in Phase 7.

- `agents/`: OpenCode agent definitions (`*.md`: frontmatter = settings, body = system prompt)
- `skills/`: reusable `SKILL.md` instructions loaded on demand
- `mcp/`: MCP server entries (published to agentregistry; routed via agentgateway)

**Remember:** agent files are convenience, not control. Tool access is enforced at agentgateway
(read-only allowlist since #115; per-role in Phase 6).

## Agents

| Agent | Model | Tools | Notes |
|---|---|---|---|
| `jira-scout` | `lab/coder` | the six read tools of `lab-tools` (#115 allowlist) and the `cite-sources` skill; nothing else | read-only, 8 steps, cites issue keys and page titles (#18) |

`catalog/tests/test_agents.py` (run by `scripts/tests/run.sh`, CI job `check`) parses each
agent's frontmatter as OpenCode 1.19.5 does. It fails on:

- an unknown key (1.19.5 passes it to the provider, silently);
- a `lab-tools` tool enabled outside jira-scout, or outside the #115 allowlist;
- a wildcard allow on `lab-tools`;
- a write permission (`edit`, `bash`, `webfetch`, `websearch`, `task`) that isn't always denied;
- a missing AC2 rule in jira-scout's prompt.

Real answers are checked in the Phase 4 verify (#118) and the golden set (#19).
