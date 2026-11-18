# Catalog

Agents (`agents/*.md`, OpenCode format), skills (`skills/*/SKILL.md`) and MCP entries (`mcp/`).
Published to agentregistry in Phase 7. Agent files are convenience, not control: tool access is
enforced at the gateway.

| Agent | Model | Tools |
|---|---|---|
| `jira-scout` | `lab/coder` | the six read tools of `lab-tools` + `cite-sources` skill; read-only, 8 steps |

`tests/test_agents.py` parses frontmatter like OpenCode 1.19.5 and fails on unknown keys,
`lab-tools` outside jira-scout or the gateway allowlist, wildcard allows, or write permissions.
