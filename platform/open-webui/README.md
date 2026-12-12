# Open WebUI

Hosted chat for the phone, in `agents` (ADRs 0018, 0026). A thin, untrusted client, like the
Copilot UI: the user signs in to `contoso`, the gateway authorizes. Deps: `agentgateway`,
`rovo-mcp` (the `/mcp` route; brings `contoso-hr` and `web-search`), `public-gateway`.

- Config is env only (`ENABLE_PERSISTENT_CONFIG=false`); admin UI changes vanish on restart.
- Login: `code.lab` → public-gateway → Open WebUI (route here; ingress admits only the edge and
  `lab.ai/chat-client`), native OIDC to realm `contoso` (client `open-webui`, auto-redirect,
  PKCE; password only, no 2FA: fake users). `platform-admin` → `admin`, `employee` → `user`, others
  `pending`. No password sign-in (`ENABLE_PASSWORD_AUTH=false`) or sign-up; sessions
  last 10 h; `X-Forwarded-Email` is ignored.
- Models: `lab-gateway` listener `web` :8082 with the user's contoso token (`system_oauth`):
  same identity and traces as OpenCode. Only `coder`/`fast`/`judge`, for every user
  (`BYPASS_MODEL_ACCESS_CONTROL`).
- Tools: one tool server, `lab-mcp` = `lab-gateway` `/mcp` (listener `http` :80) with the
  user's contoso access token (`system_oauth`); gateway rules and the contoso-hr exchange apply.
- Same assistant as OpenCode's `contoso-assistant`: lab-gateway prepends its prompt on listener
  `web` (`catalog/chat_prompt.py`; no env for a default prompt here); max 16 tool rounds.
- Off: built-in tools (`DEFAULT_MODEL_METADATA`; `lab-mcp` is on by default), code execution,
  Python tools/functions, image gen, memories, background title/tag calls,
  telemetry, Hugging Face downloads.
- Web search is a tool, not a chat feature: built-in search is off and the model calls
  `web_search`/`web_fetch` on `lab-mcp` as the user (traced, role rules apply). No pod in
  `agents` has internet egress.
- History: SQLite on PVC `open-webui-data` (prune disabled), `Recreate`.
- Gotcha: after the contoso session ends (SSO idle 30 min / max 10 h) the chat stays signed in
  but model calls and tool turns fail ("Failed to connect to MCP server 'lab-mcp'") until the
  user signs out and in again; no request reaches the gateway. Open WebUI refreshes the 10 min token only when
  < 5 min are left, so after an explicit contoso sign-out tools keep working up to ~5 min.
- Gotcha: count chat tool calls from the saved message `output`, not gateway spans: a gateway
  retry adds a `tools/call` span.
- Gotcha: smoke spends Ana's whole e2e token budget, which refills in hourly steps in the proxy's
  memory: a rerun on a kept cluster within the hour fails until `lab-gateway` restarts.
- Gotcha: `ENABLE_PLUGINS=false` also turns tool servers off; tools/functions are off one by one.
- The old trusted-header admin `owner@lab.xmunoz.dev` can't sign in any more (its chats stay in
  the DB); it only keeps the first contoso user from becoming admin.
- Gotcha: realm import skips existing realms: on the VM the client was added in the console.
- Env var names change between releases: check `backend/open_webui/config.py` at the pinned tag
  on every upgrade (docs.openwebui.com shows latest only).

**Secrets** (owner, ns `agents`): `open-webui` (`secret-key`), `open-webui-oidc` (`client-secret`, = `identity/keycloak-open-webui`).
Rotating `secret-key` logs everyone out.

Docs: https://github.com/open-webui/open-webui/tree/v0.13.3
