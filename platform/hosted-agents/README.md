# hosted-agents

Hosted agents (ADRs 0032, 0035, 0038): one runtime, one Deployment and Keycloak client per agent, each an
OpenAI-style `/v1/chat/completions` in `agents` that acts as the signed-in user (Foundry Agent
Service with OBO). Agents: `contoso-assistant` (everyone), `contoso-coder` (role
`developer`, web tools, and GitHub as the user: reads, and writes only to `coder/` branches and PRs it can't merge). Deps: `keycloak`, `rovo-mcp`, `public-gateway` (the smoke links GitHub through it).

- **Add an agent:** `catalog/agents/<name>.md`, `catalog/prompts/<name>.md`, an inventory entry with
  `hosted: {model, maxToolCalls, role?, linkedAccount?}` (`catalog/inventory.yaml`), its `tools` (servers or
  `<server>:<tool>`) in the same entry, then `python3 catalog/hosted.py`. It writes `manifests/<name>.{yaml,json}`,
  `manifests/kustomization.yaml`, the web chat's menus (`platform/open-webui/manifests/models.json`) and its client in Keycloak's `contoso.json`, env, e2e Secret and
  `check-secrets.sh` (`check.sh` fails if stale). The owner creates its two Secrets (below).
- Caller: `lab-gateway`'s proxy only, with the user's token `aud: <agent>`; otherwise 401. With
  `role`, a user without it gets 403 (Open WebUI still lists the model to everyone).
- Gateway route (model `<agent>`, ns `platform`): listeners `http`, `web` and `eval` (CI's eval
  identities; the agent's own calls still go to `http`, so they count against its per-`sub` user
  bucket, not `eval.yaml`'s); the proxy exchanges the caller's `lab-gateway` token (client
  `lab-gateway-exchange`) for `aud: <agent>`. Responses report zero `usage`: the budget already
  counted the run's model calls. The web chat (Open WebUI) defaults to `contoso-assistant`.
- Hop: the agent exchanges it at Keycloak (its own confidential client) for the user's `aud:
  lab-gateway, lab-gateway-exchange` token, then calls its model and `/mcp` on listener `http`,
  so the gateway's budgets, traces, role rules and contoso-hr exchange see the user.
- Linked account (`hosted.linkedAccount`, `contoso-coder`: `github`): after the exchange the agent asks
  Keycloak (brokering API V2, its own client + the user's `aud: <agent>` token) for the user's stored
  token and holds it for the run; none (not linked, expired) → the answer "Link GitHub: <Account
  Console URL>" with no model or tool call. Other agents' clients are refused (403).
- Prompt and tools: `manifests/<agent>.json` (prompt with its skills inlined; the tools whose
  `catalog/mcp/*.yaml` entry lists it), offered only where `/mcp` lists them for the user. The
  caller's tools and results are dropped; its system text (ADR 0038, an Open WebUI project's
  instructions) follows the prompt as capped, fenced user preferences that can't change rules, tools or
  citations. `agent_tools: {"<mcp server>": false}` in the request (the catalog's `target`) drops that server's
  tools for the run; true, unknown servers and other shapes change nothing, so a request only narrows. A run ends after `maxToolCalls` with
  "Stopped: …"; `X-Agent-Tools` lists the tools the model asked for.
- Code: `manifests/agent.py` (standard library, from a ConfigMap; tests `manifests/test_agent.py`,
  `catalog/tests/test_hosted.py`). `stream: true`: a chunk per tool call, then the answer;
  `X-Agent-Display: web` adds Open WebUI status events and `<details>` per call.

## Gotchas
- Accepted risk (owner decision): contoso-coder reads the user's private GitHub data and also has
  `web_search`/`web_fetch`. An instruction planted in an issue, PR, file or web page could make the
  model put private content in a search query or fetch URL. Only the prompt defends; the GitHub
  token itself never reaches the model.
- The VM's realm isn't re-imported: the reconcile Job applies a new client, but the owner makes its
  Secrets first (Keycloak won't start without `keycloak-<agent>`).
- Via `lab-gateway` a non-streamed run must answer within 30 s, else 504 (streams aren't cut).
  e2e mock: calls the tool named in the question; "again and again" loops; "pause 5 seconds".
- Removing an agent keeps its client in `contoso.json` and its secret in Keycloak's env: delete the
  client there and in Keycloak, run `catalog/hosted.py`, then the owner drops its Secrets.

**Secrets** (owner) per agent: `agents/<agent>-client` (`client-secret`) = `identity/keycloak-<agent>`.
Docs: https://www.keycloak.org/securing-apps/token-exchange (26.8, standard token exchange)
