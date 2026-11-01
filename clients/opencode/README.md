# OpenCode client config

`opencode.json.example` points OpenCode at **one model endpoint and one MCP endpoint: the gateway**.
No provider keys or per-tool credentials live on the laptop.

Setup (Phase 2):
```bash
mkdir -p ~/.config/opencode
cp clients/opencode/opencode.json.example ~/.config/opencode/opencode.json
# open the tunnel first, e.g.: ssh -N -L 8080:localhost:<gateway-port> $VM_SSH_USER@$VM_SSH_HOST
export LAB_GATEWAY_KEY=...   # from .env
opencode
```

Agents and skills from `catalog/` get linked into `~/.config/opencode/` by `sync.sh` (Phase 7;
until then, symlink manually).

Notes:
- `baseURL` must end in `/v1`.
- Hostnames, ports and paths are placeholders until agentgateway routes are defined in Phase 2.
- Phase 4 adds the Atlassian MCP server directly; Phase 6 moves tools behind the gateway.
