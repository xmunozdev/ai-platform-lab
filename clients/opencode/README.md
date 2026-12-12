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

**MCP `lab-tools`** = the gateway's `/mcp` (`oauth: false`). Denied for every agent
(`"lab-tools_*": "deny"`), so `build`/`plan` don't carry the schemas. Only `contoso-assistant`
allows its read tools (Rovo's six, contoso-hr's three) one by one (last matching rule wins). `catalog/tests` enforces this.

`baseURL` must end in `/v1`. Force a 429 to watch failover: ~40 quick `fast` requests through
`127.0.0.1:8089/v1/chat/completions`.
