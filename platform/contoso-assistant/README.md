# contoso-assistant

The hosted agent (ADR 0032): an OpenAI-style `/v1/chat/completions` in `agents` that acts as
the signed-in user, like a Foundry agent with OBO. Deps: `keycloak`, `rovo-mcp`.

- Caller: `lab-gateway`'s proxy only (NetworkPolicy), with the user's token `aud:
  contoso-assistant`. No token or another audience → 401; Keycloak refusing the exchange → 401.
- Gateway route (`manifests/gateway-model.yaml`, ns `platform`): model `contoso-assistant` on
  listeners `http`, `web` and `eval` (CI's eval identities; the agent's own calls still go to
  `http`, so they count against its per-`sub` user bucket, not `eval.yaml`'s); the proxy exchanges the caller's `lab-gateway` token (client
  `lab-gateway-exchange`, Secret `platform/lab-gateway-exchange`) for `aud: contoso-assistant`.
  Responses report zero `usage`: the budget already counted the run's `coder` calls. The web chat
  (Open WebUI) defaults to it; its smoke covers listener `web`.
- Hop: the agent exchanges it at Keycloak (client `contoso-assistant`, confidential) for the
  user's `aud: lab-gateway, lab-gateway-exchange` token, then calls model `coder` and `/mcp` on
  listener `http` with it, so the gateway's budgets, traces, role rules and contoso-hr exchange
  see the user.
- Prompt and tools: `manifests/catalog.json`, written by `catalog/chat_prompt.py` (the agent's
  prompt with its skills inlined; the tools whose `catalog/mcp/*.yaml` entry lists it), offered
  only where `/mcp` lists them for the user. The caller's system messages, tools and tool
  results are dropped. A run ends after 8 tool calls with "Stopped: …". The answer's
  `X-Agent-Tools` header lists the tools the model asked for, in order (a name outside the
  catalog as `other`), for the evals.
- Code: `manifests/agent.py`, standard library only, mounted from a ConfigMap into the pinned Python
  base image (no image of our own). Tests: `manifests/test_agent.py` (`scripts/tests/run.sh`).
  `stream: true`: headers and a first chunk once the exchange succeeds, an empty chunk per tool
  call, then the answer and `[DONE]` (no `X-Agent-Tools`; a late failure ends it with "Error: …").
  With `X-Agent-Display: web` (lab-gateway's listener `web`) it adds Open WebUI status events per step
  and a `<details type="tool_calls">` entry per call before the answer; it strips those from history.

## Gotchas

- The VM's realm isn't re-imported: the owner made the client; its `lab-gateway-exchange`
  audience mapper is needed for contoso-hr tools (without it the exchange answers fine and
  contoso-hr's exchange at the gateway fails).
- Through `lab-gateway`, a non-streamed run must answer within the listener's 30 s backend
  timeout (to headers), else 504 and the gateway's retry runs it again; streamed runs aren't cut.
- The token endpoint ref is checked as from kind `AgentgatewayModel`: Keycloak's ReferenceGrant
  `agentgateway-jwks` lists it.
- e2e: the model mock calls the tool named in the question and echoes its result; "again and
  again" makes it call tools forever; "pause 5 seconds" delays each model reply (a slow run).

**Secret** (owner, ns `agents`): `contoso-assistant-client` (`client-secret`), the same value as
`identity/keycloak-contoso-assistant`.

Docs: https://www.keycloak.org/securing-apps/token-exchange (26.8, standard token exchange)
