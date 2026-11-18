# Open WebUI + SearXNG

Hosted chat for the phone, in `agents` (ADR 0018). A thin, untrusted client, like the Copilot
UI: the edge logs the user in, the gateway authorizes model calls. Deps: `agentgateway`.

- Config is env only (`ENABLE_PERSISTENT_CONFIG=false`); admin UI changes vanish on restart.
- Trusts only `X-Forwarded-Email` (from oauth2-proxy; ingress admits only `lab.ai/chat-client`).
  `owner@lab.xmunoz.dev` is admin, anyone else `pending`.
- Models: `lab-gateway` listener `chat` with the static key (the gateway sees "Open WebUI", not
  the user). Only `coder`/`fast`/`judge`.
- Off: code execution, plugins/tools, image gen, memories, background title/tag calls,
  telemetry, Hugging Face downloads.
- Web search via in-cluster SearXNG (the only pod here with internet egress, :443); results go
  to the model as-is (no embeddings). Not traced at the gateway until search is an MCP tool.
- History: SQLite on PVC `open-webui-data` (prune disabled), `Recreate`.
- Env var names change between releases: check `backend/open_webui/config.py` at the pinned tag
  on every upgrade (docs.openwebui.com shows latest only).

**Secrets** (owner, ns `agents`): `open-webui` (`secret-key`), `lab-gateway-chat-key` (`key`).
Rotating `secret-key` logs everyone out.

Docs: https://github.com/open-webui/open-webui/tree/v0.13.3 ·
https://docs.searxng.org/admin/settings/index.html
