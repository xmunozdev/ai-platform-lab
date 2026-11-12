# MCP server entries

One YAML file per MCP server, published to agentregistry in Phase 7.
Planned entries:
- `atlassian-rovo.yaml` (remote, via `lab-gateway` `/mcp` with a gateway-held read-only token, ADR 0019; Phase 4)
- `contoso-hr.yaml` (ours, behind agentgateway with token exchange; Phase 6)

Metadata to include for each: owner, description, tools, read/write, data classification, auth method.
