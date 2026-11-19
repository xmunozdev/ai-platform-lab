# Catalog

Agents (`agents/*.md`, OpenCode format), skills (`skills/*/SKILL.md`) and MCP entries (`mcp/`).
Published to agentregistry in Phase 7. Agent files are convenience, not control: tool access is
enforced at the gateway.

| Agent | Model | Tools |
|---|---|---|
| `contoso-assistant` | `lab/coder` | the read tools of `lab-tools` (Rovo, contoso-hr) + `cite-sources` skill; read-only, 8 steps |

`tests/test_agents.py` parses frontmatter like OpenCode 1.19.5 and fails on unknown keys,
`lab-tools` outside contoso-assistant or the gateway allowlist, wildcard allows, or write permissions.

The hosted chat gets the same prompt: `python3 catalog/chat_prompt.py` writes it (with
`cite-sources` inlined) to `platform/agentgateway/manifests/chat-prompt.yaml`, which lab-gateway
prepends on listener `chat`. Re-run it after editing the agent or the skill; the tests fail if stale.
