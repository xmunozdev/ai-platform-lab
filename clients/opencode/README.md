# OpenCode config

`opencode.json.example` (copied by `lab setup`) points OpenCode at one model endpoint and one
MCP endpoint, both the gateway via `lab proxy` (`127.0.0.1:8089` → `api.lab.xmunoz.dev`, no tunnel).
No keys on the laptop.
Pinned version: `VERSION`.

| Alias | Use |
|---|---|
| `coder` | default; use for OpenCode work |
| `fast` | `small_model` (titles); Groq, 8K tok/min, too small for full OpenCode prompts |
| `judge` | evals |
| `contoso` | the router: picks the hosted agent that answers and names it (ADR 0051) |
| `contoso-assistant` | the hosted agent (prompt, tools, 8 tool calls); agent `contoso-assistant` uses it; `options.agent_tools: {"<mcp server>": false}` switches a server's tools off, never on |

The aliases are for builders (group `developer` or role `platform-admin`); anyone else gets 403 and picks
`lab/contoso-assistant` (and sets `small_model` to it, or titles fail).

**MCP `lab-tools`** = the gateway's `/mcp` (`oauth: false`). Denied for every agent
(`"lab-tools_*": "deny"`), so no agent carries the schemas; `contoso-assistant` calls the tools
inside the hosted agent, as the signed-in user. `platform/catalog/tests` enforces this.
Try it: `opencode run --agent contoso-assistant "my open issues"`.

`baseURL` must end in `/v1`. Force a 429 to watch failover: ~40 quick `fast` requests through
`127.0.0.1:8089/v1/chat/completions`.
