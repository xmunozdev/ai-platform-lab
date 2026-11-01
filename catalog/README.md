# Catalog

Source of truth (in Git) for the building blocks agents use. Published to agentregistry in Phase 7.

- `agents/`: OpenCode agent definitions (`*.md`: frontmatter = settings, body = system prompt)
- `skills/`: reusable `SKILL.md` instructions loaded on demand
- `mcp/`: MCP server entries (published to agentregistry; routed via agentgateway)

**Remember:** agent files are convenience, not control. Tool access is enforced at agentgateway (Phase 6).
