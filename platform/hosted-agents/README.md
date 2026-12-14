# hosted-agents

Hosted agents (ADRs 0032, 0035): one runtime, one Deployment and Keycloak client per agent, each an
OpenAI-style `/v1/chat/completions` in `agents` that acts as the signed-in user (Foundry Agent
Service with OBO). Today: `contoso-assistant`. Deps: `keycloak`, `rovo-mcp`.

- **Add an agent:** `catalog/agents/<name>.md`, `catalog/prompts/<name>.md`, an inventory entry with
  `hosted: {model, maxToolCalls}` (`catalog/inventory.yaml`), its tools' `agents:` in
  `catalog/mcp/`, then `python3 catalog/hosted.py`. It writes `manifests/<name>.{yaml,json}`,
  `manifests/kustomization.yaml` and its client in Keycloak's `contoso.json`, env, e2e Secret and
  `check-secrets.sh`; `check.sh` fails if any is stale. The owner creates its two Secrets (below).
- Caller: `lab-gateway`'s proxy only (NetworkPolicy), with the user's token `aud: <agent>`. No
  token or another audience → 401; Keycloak refusing the exchange → 401.
- Gateway route (model `<agent>`, ns `platform`): listeners `http`, `web` and `eval` (CI's eval
  identities; the agent's own calls still go to `http`, so they count against its per-`sub` user
  bucket, not `eval.yaml`'s); the proxy exchanges the caller's `lab-gateway` token (client
  `lab-gateway-exchange`) for `aud: <agent>`. Responses report zero `usage`: the budget already
  counted the run's model calls. The web chat (Open WebUI) defaults to `contoso-assistant`.
- Hop: the agent exchanges it at Keycloak (its own confidential client) for the user's `aud:
  lab-gateway, lab-gateway-exchange` token, then calls its model and `/mcp` on listener `http`,
  so the gateway's budgets, traces, role rules and contoso-hr exchange see the user.
- Prompt and tools: `manifests/<agent>.json` (prompt with its skills inlined; the tools whose
  `catalog/mcp/*.yaml` entry lists it), offered only where `/mcp` lists them for the user. The
  caller's system messages, tools and tool results are dropped. A run ends after `maxToolCalls`
  with "Stopped: …". The answer's `X-Agent-Tools` header lists the tools the model asked for.
- Code: `manifests/agent.py`, standard library only, mounted from a ConfigMap into the pinned Python
  image. Tests: `manifests/test_agent.py`, `catalog/tests/test_hosted.py` (`scripts/tests/run.sh`).
  `stream: true`: a first chunk once the exchange succeeds, an empty chunk per tool call, then the
  answer and `[DONE]`. `X-Agent-Display: web` (listener `web`) adds Open WebUI status events and a
  `<details type="tool_calls">` entry per call.

## Gotchas

- The VM's realm isn't re-imported: the reconcile Job applies a new client, but the owner makes its
  Secrets first (Keycloak won't start without `keycloak-<agent>`).
- Through `lab-gateway`, a non-streamed run must answer within 30 s (to headers), else 504 and the
  gateway's retry runs it again; streamed runs aren't cut.
- e2e: the model mock calls the tool named in the question and echoes its result; "again and
  again" calls tools forever; "pause 5 seconds" delays each model reply.

**Secrets** (owner) per agent: `agents/<agent>-client` (`client-secret`), the same value as
`identity/keycloak-<agent>`.

Docs: https://www.keycloak.org/securing-apps/token-exchange (26.8, standard token exchange)
