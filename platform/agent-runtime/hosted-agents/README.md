# hosted-agents

Hosted agents (ADRs 0032, 0035, 0038): one runtime, one Deployment, service account and Keycloak client per agent, each an
OpenAI-style `/v1/chat/completions` in `agents` that acts as the signed-in user (Foundry Agent
Service with OBO). Agents: `contoso-assistant` (group `employee`), `contoso-coder` (platform role
`developer`, web tools, and GitHub as the user: reads, and writes only to `coder/` branches and PRs it can't merge). Deps: `keycloak`, `mcp-gateway`, `public-gateway` (the smoke links GitHub through it).

- **Add an agent:** the hub portal's `/agents/new` form does all of this in one PR (the realm change waits for the owner's `human-approved`); by hand: `tenants/contoso/agents/<name>.md`, `tenants/contoso/agents/prompts/<name>.md`, an inventory entry with
  `hosted: {model, maxToolCalls, linkedAccount?}` (`tenants/contoso/agents/inventory.yaml`), a role of `tenants/contoso/roles.yaml` listing it in `agents` (who may call it), its `tools` (servers or
  `<server>:<tool>`) in the same entry, then `python3 platform/catalog/hosted.py`. It writes `manifests/<name>.{yaml,json}`,
  `manifests/kustomization.yaml`, the web chat's menus (`platform/experience/open-webui/manifests/models.json`) and its client in Keycloak's `contoso.json` (`check.sh` fails if stale). No Secret to make: the agent signs in
  to Keycloak with its pod's service-account token (below).
- Caller: `lab-gateway`'s proxy only, with the user's token `aud: <agent>`; otherwise 401. With
  a role granting the agent (`agents` in `tenants/contoso/roles.yaml`), a user whose token has none of its groups gets 403 (Open WebUI still lists the model to everyone).
- Gateway route (model `<agent>`, ns `platform`): listeners `http`, `web` and `eval` (CI's eval
  identities; the agent's own calls still go to `http`, so they count against its per-`sub` user
  bucket, not `eval.yaml`'s); the proxy exchanges the caller's `lab-gateway` token (client
  `lab-gateway-exchange`) for `aud: <agent>`. Responses report zero `usage`: the budget already
  counted the run's model calls. The web chat (Open WebUI) defaults to `contoso-assistant`.
- Identity (ADR 0040): the agent's client uses "Signed JWT - Federated" with identity provider `kubernetes` and
  subject `system:serviceaccount:agents:<agent>`; the pod mounts that service account's token (audience: the
  realm's issuer, 10 min, renewed by the kubelet) and sends it as `client_assertion` at every Keycloak call. A pod
  with another service account's token is refused. Accepted risk: these tokens have no reuse protection
  (anyone holding one can use it until it expires); the NetworkPolicy and the short life are the limit.
- Hop: the agent exchanges it at Keycloak (its own confidential client) for the user's `aud:
  lab-gateway, lab-gateway-exchange` token, then calls its model and `/mcp` on listener `http`,
  so the gateway's budgets, traces, role rules and contoso-hr exchange see the user.
- Linked account (`hosted.linkedAccount`, `contoso-coder`: `github`): after the exchange the agent asks
  Keycloak (brokering API V2, its own client + the user's `aud: <agent>` token) for the user's stored
  token and holds it for the run; none (not linked, expired) → the answer "Link GitHub: <Account
  Console URL>" with no model or tool call. Other agents' clients are refused (403).
- Prompt and tools: `manifests/<agent>.json` (prompt with the text of the skills it lists; those skills' tools are among its tools; the tools whose
  `tenants/contoso/tools/*.yaml` entry lists it), offered only where `/mcp` lists them for the user. The
  caller's tools and results are dropped; its system text (ADR 0038, an Open WebUI project's
  instructions) follows the prompt as capped, fenced user preferences that can't change rules, tools or
  citations. `agent_tools: {"<mcp server>": false}` in the request (the catalog's `target`) drops that server's
  tools for the run; true, unknown servers and other shapes change nothing, so a request only narrows. A run ends after `maxToolCalls` with
  "Stopped: …"; `X-Agent-Tools` lists the tools the model asked for.
- Sub-agents (ADR 0041): an inventory entry's `agents: [contoso-coder]` gives the agent a tool
  `ask_contoso_coder(query)`. It asks that hosted agent as a model call on listener `http` with the
  user's exchanged token, so the callee's role rule, budget and audit records apply under the user's `sub`;
  a user the callee refuses (401/403) gets "Not available to you" and the callee runs nothing. One level: the
  catalog rejects a callee that itself lists `agents`. `agent_tools: {"contoso-coder": false}` drops it.
- Workflows (ADR 0042): `tenants/contoso/workflows/<name>.yaml` (trigger `chat` or `{schedule: "<cron>"}` (no role), steps `tool` / `agent` / `if`; a role of `tenants/contoso/roles.yaml` lists it in `workflows`) is model
  `workflow-<name>` on lab-gateway, served by one runner Deployment `workflows` (`manifests/workflows/workflow.py` on agent.py;
  `python3 platform/catalog/hosted.py` writes its manifests, models and its Keycloak client, federated like an agent's). It exchanges the
  caller's `aud: workflows` token for their lab-gateway token, 403 without the workflow's role, and runs each step as the user: a tool
  /mcp doesn't list for them or an agent that refuses them fails the step ("Not available to you") and ends the run; after `maxSteps`
  "Stopped: …". The answer lists every step and its status, then the last result.
  An `approval: {role, text}` step parks the run ("Waiting for approval (run <id>)"; its record is on the PVC `workflows-state`, so it
  survives a restart). A person with that role who isn't the requester decides through the `workflows` MCP server the same pod serves
  behind `/mcp` (`list_pending_approvals`, `approve`, `reject`; the gateway exchanges their token for `aud: workflows`, the runner asks
  Keycloak's introspection). The steps after it run as the approver (ADR 0045): the runner exchanges the approver's token through
  its client `workflows`, so a tool sees their roles; a tool marked `afterApproval` takes only that token. A refused exchange leaves the
  run waiting. The booking's own log line names requester, approver and caller.
- Code: `manifests/agent.py` (standard library, from a ConfigMap; tests `manifests/test_agent.py`,
  `platform/catalog/tests/test_hosted.py`). `stream: true`: a chunk per tool call, then the answer;
  `X-Agent-Display: web` adds Open WebUI status events and `<details>` per call.

## Gotchas
- An answer sent before the request's body is read closes the connection (`Handler.send`): the gateway shares its connections between callers, and leftover bytes would start the next request.
- A smoke reading a Secret the runner reads (webhook key) strips it like the runner does: an owner's file ends in a newline.
- A role is its IdP groups: a smoke that revokes access removes the group (`ct.group`), a realm role changes nothing for users; an open-webui model list is the chat workflows only.
- A Deployment with a claim keeps `type: RollingUpdate` with `maxSurge: 0, maxUnavailable: 1`: Flux's dry-run refused a switch to `Recreate` on the live Deployment (its rollingUpdate stays).
- Timer: a workflow with `trigger: {schedule: "<cron>"}` (five fields, UTC) runs at that minute as the runner's own client `workflows` (realm role `workflow-runner`, shared by every timer; tool steps whose roles name it; granting it a tool is a catalog change, the hub portal's builder grants nothing), has no role and is never a chat model; its runs are in the history with trigger `schedule`. A minute missed while the pod is down is not caught up. `kill -USR1 1` in the runner starts every timer workflow now (the smoke). A scheduled workflow has no agent steps (so no model budget to spend). Runs start one after another: a run over a minute long delays the next minute's.
- Webhook: `trigger: {webhook: jira}` (`tenants/contoso/workflows/jira-triage.yaml`) runs on a signed POST to `api.lab/hooks/<name>` as the same client and role as a timer, tool steps only, `{{issue}}` the new issue's key. The runner checks `X-Hub-Signature: sha256=<HMAC-SHA256 of the raw body>` with Secret `workflow-<name>-hook` (key `secret`, made by the owner; without it every request is 401), answers 202 at once, runs one delivery per `X-Atlassian-Webhook-Identifier` (kept 30 days) and ignores events other than `jira:issue_created`. Its port 8082 serves only `/hooks/<name>`; public-gateway's route sends only POST `/hooks/` there, and only that proxy's NetworkPolicy reaches the port. Rotating the key: replace the Secret (the pod sees it within a minute).
- History: every run is kept 30 days on the claim (trigger, steps with status and result, requester, approver). `my_runs` lists the
  caller's own; `GET :8081/runs` lists all, for the hub portal pod only (NetworkPolicy). Results are stored as the steps returned them, so confidential tool output (HR data) is kept 30 days and shown to the portal's owner.
- Any person holding an approval step's role may decide it (not only the requester's own manager), never their own request; approving
  takes a client that calls `/mcp` (no web chat path yet).
- Accepted risk (owner to confirm): the runner acts as an approver for the steps after their approval; only its code and the
  NetworkPolicy limit that. A user's text never reaches an `afterApproval` tool: those steps are fixed in Git, their arguments come
  from the requester's message ({{start}}, {{end}}) and the approved text.
- Rule of Two (ADR 0048): each tool's `flow` in `tenants/contoso/tools/<server>.yaml` says whether its result is `untrusted` or `private`
  and whether it is `egress`. A run that has read both kinds is offered no egress tool any more; a call to one is refused before
  `/mcp` and the answer names it (a model that just stops is only told to say why). A sub-agent has the flags of its own tools;
  it and a workflow's agent step start from what their caller read (`agent_reads`).
  Per run: the next message starts afresh, with earlier answers (not tool results) in its history. GitHub content counts as private
  only, so an instruction planted in an issue is still up to the prompt.
- The VM's realm isn't re-imported: the reconcile Job applies a new client and the `kubernetes` identity
  provider. It fails (naming the flow) if the realm's client authentication flow lacks "Signed JWT -
  Federated": Authentication → duplicate the flow, add that execution (alternative), bind it to Clients.
- The first deploy after ADR 0040 needs no Secret: the owner deletes `agents/<agent>-client` and
  `identity/keycloak-<agent>` for each hosted agent (old ones are unused).
- Via `lab-gateway` a non-streamed run must answer within 30 s, else 504 (streams aren't cut).
  e2e mock: calls the tool named in the question; "again and again" loops; "pause 5 seconds".
- Removing an agent keeps its client in `contoso.json` and Keycloak: delete the client there and in
  Keycloak, then run `platform/catalog/hosted.py`.
Docs: https://www.keycloak.org/securing-apps/token-exchange (26.8, standard token exchange)
