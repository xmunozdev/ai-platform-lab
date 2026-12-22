# Open WebUI

Hosted chat for the phone, in `agents` (ADRs 0018, 0026). A thin, untrusted client, like the
Copilot UI: the user signs in to `contoso`, the gateway authorizes. Deps: `agentgateway`,
`contoso-assistant` (the default model; brings `mcp-gateway`, `contoso-hr`), `public-gateway`.

- Config is env only (`ENABLE_PERSISTENT_CONFIG=false`); admin UI changes vanish on restart.
- Login: `code.lab` → public-gateway → Open WebUI (route here; ingress admits only the edge and
  `lab.ai/chat-client`), native OIDC to realm `contoso` (client `open-webui`, auto-redirect,
  PKCE; password only, no 2FA: fake users). `employee` → `user`, others
  `pending`; nobody is admin (below). No password sign-in (`ENABLE_PASSWORD_AUTH=false`) or sign-up; sessions
  last 10 h; `X-Forwarded-Email` is ignored.
- Models: `lab-gateway` listener `web` :8082 with the user's contoso token (`system_oauth`):
  same identity and traces as OpenCode. The listener serves only the hosted agents, for every user
  (`BYPASS_MODEL_ACCESS_CONTROL`), never a bare alias; default `contoso-assistant` (ADR 0032): it
  holds the prompt and calls `/mcp` (Jira, Confluence, HR, `web_search`/`web_fetch`) as the user.
- Projects: an Open WebUI folder with instructions and files, private to its owner (folder sharing
  off). Files go into the user message whole (`BYPASS_EMBEDDING_AND_RETRIEVAL`; no
  embeddings or vector DB, no search-query model call), 10 MB each (server-enforced), 10 per project (`FOLDER_MAX_FILE_COUNT`, the UI's
  limit); the instructions reach the agent as user preferences (ADR 0038). `DEFAULT_MODEL_PARAMS` sets
  `function_calling: legacy`: folder files are only added in that mode. Big projects need embeddings (later): a turn's text above 1 MiB is refused by the agent (413).
- MCP server and sub-agent menus: each hosted agent shows one On/Off menu per MCP server or sub-agent it uses (all On); Off sends
  `agent_tools: {"<server>": false}` and the agent drops that server's tools. Model controls live in the
  DB (table `model`, no env var): `manifests/seed.py` upserts the rows (`models.json`, generated from
  the catalog by `platform/catalog/hosted.py`) at each start, beside Open WebUI; a row without base model
  overrides the gateway's model of the same id.
- No admin: v0.13.3 lets any admin read every user's folders and files whatever `ENABLE_ADMIN_CHAT_ACCESS`
  says (`routers/folders.py`, `routers/files.py`), so `OAUTH_ADMIN_ROLES` is empty and `platform-admin` is
  a plain user; settings are env-only anyway. A user already `admin` is demoted at the next sign-in.
- No tools here: no tool server, and no path to `/mcp` (listener `http` :80; NetworkPolicy).
- Off: built-in tools (`DEFAULT_MODEL_METADATA`), tool servers, code execution, Python
  tools/functions, built-in web search, image gen, memories, background title/tag calls,
  telemetry, Hugging Face downloads. No pod in `agents` has internet egress.
- History: SQLite on PVC `open-webui-data` (prune disabled), `Recreate`.
- Gotcha: after the contoso session ends (SSO idle 30 min / max 10 h) the chat stays signed in
  but model calls fail until the user signs out and in again (one request still reaches the
  gateway; the agent calls no tool). Open WebUI refreshes the 10 min
  token only when < 5 min are left, so after an explicit contoso sign-out chats keep working up to ~5 min.
- The hosted agent streams: listener `web` sets `X-Agent-Display: web`, so it sends each step as a
  status event ("Searching: …") and puts one tool entry per call (name, arguments; no result) before
  the answer. OpenCode and the evals (listener `http`/`eval`) get the plain answer.
- Gotcha: users who picked a model in their settings keep it; `DEFAULT_MODELS` applies only to
  users with none.
- Gotcha: smoke spends Ana's whole e2e token budget, which refills in hourly steps in the proxy's
  memory: a rerun on a kept cluster within the hour fails until `lab-gateway` restarts.
- The old trusted-header admin `owner@lab.xmunoz.dev` can't sign in any more (its chats stay in
  the DB); it only keeps the first contoso user from becoming admin.
- Gotcha: the model list is fetched with the user's own sign-in and kept in memory: after a pod
  restart a user whose contoso session ended sees no models until they sign in again.
- Gotcha: a turn in a saved chat (`chat_id`) needs the answer's message `id` (409 without); the
  answer is then saved in the chat, not returned.
- Gotcha: realm import skips existing realms: on the VM the client was added in the console.
- Env var names change between releases: check `backend/open_webui/config.py` at the pinned tag
  on every upgrade (docs.openwebui.com shows latest only).

**Secrets** (owner, ns `agents`): `open-webui` (`secret-key`), `open-webui-oidc` (`client-secret`, = `identity/keycloak-open-webui`).
Rotating `secret-key` logs everyone out.

Docs: https://github.com/open-webui/open-webui/tree/v0.13.3
