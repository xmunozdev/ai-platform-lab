# hosted-agents

Hosted agents (ADRs 0032, 0035): one runtime, and per agent one Deployment, service account and Keycloak client, each an OpenAI-style
`/v1/chat/completions` in `agents` that acts as the signed-in user (Foundry Agent Service with OBO). Deps: `keycloak`, `mcp-gateway`, `public-gateway`, and the agents' tools (`contoso-hr`, `web-search`, `penpot-mcp`).

- **Add an agent:** the hub portal's `/agents/new`, or one file `tenants/contoso/agents/<name>.yaml` (ADR 0050; steps in `platform/catalog/README.md`), then
  `python3 platform/catalog/hosted.py` writes everything else. It waits for `human-approved`; there is no Secret to make.
- **Request path:** `lab-gateway` exchanges the caller's token for `aud: <agent>`; the agent (`manifests/agent.py`) signs in with its pod's service-account token (ADR 0040), exchanges
  that for the user's `lab-gateway` token and calls its model and `/mcp` on listener `http`, so budgets, roles and audit see the user. Not from the gateway → 401, not in its `groups` → 403.
- **Tools:** those whose catalog entry lists the agent, among those `/mcp` lists for the user; a request can only narrow them (`agent_tools`). `linkedAccount`: the user's
  GitHub token, else a "Link GitHub" answer. Sub-agents are tools, one level (ADR 0041). Rule of Two (ADR 0048): a run that read both untrusted and private data loses its egress tools, one that read HR data (a `confidential` server's) at once, but for asking for an approval (ADR 0053); on GitHub only files of the user's own repositories aren't untrusted.
- **Router** (ADR 0051): model `contoso` (`router: true`, `manifests/router.py`) hands the conversation to one agent whose file has a `when` line and whose `groups` the user is in. It has no tools.
- **Workflows** (ADRs 0042, 0045): `tenants/contoso/workflows/<name>.yaml` is model `workflow-<name>`, run by Deployment `workflows` (`manifests/workflows/workflow.py`) as the caller, and after an
  approval as the approver. People decide, and see their runs, in the web chat's Approvals (model `workflow-approvals`, no model call; only Open WebUI's tokens reach it) or with `lab approvals`. An agent asks for an approval with a tool that has `starts` (`request_leave`, ADR 0052) and reads how it went with `my_runs`. Timers (UTC) and webhooks run as client `workflows` (role `workflow-runner`), tool steps only. Runs are kept 30 days on PVC `workflows-state`.
- Tests: `manifests/test_*.py`, `platform/catalog/tests/test_hosted.py`. e2e mock: calls the tool named in the question; "again and again" loops; "pause 5 seconds".

## Gotchas

- A non-streamed run must answer within 30 s through `lab-gateway`, else 504; streams aren't cut. Responses report zero `usage`: the inner model calls were already counted.
- An answer sent before the request's body is read must close the connection (`Handler.send`): the gateway shares connections between callers.
- The claim's Deployment keeps `RollingUpdate` with `maxSurge: 0`: Flux's dry-run refuses a switch to `Recreate` on the live one.
- Timers: a minute missed while the pod is down isn't caught up, and a run over a minute long delays the next. `kill -USR1 1` in the runner starts them all now.
- Webhook (`trigger: {webhook: jira}`): a signed POST to `api.lab/hooks/<name>`; without Secret `workflow-<name>-hook` every request is 401.
- Removing an agent leaves its Keycloak client, without its audience on `lab-gateway-exchange`: delete it in the console.
- Accepted risks: service-account tokens have no reuse protection (short life and NetworkPolicy limit it). The runner acts as the approver after an approval, and anyone with the step's role may
  approve (never their own request). Stored results can hold HR data, shown to the portal's owner. A file in the user's own repository counts as theirs, whoever wrote it (a fork, a merged pull request).

**Secrets** (owner, ns `agents`): `workflow-<name>-hook` (`secret`, the webhook's HMAC key; a replaced one is live within a minute).

Docs: https://www.keycloak.org/securing-apps/token-exchange (26.8, standard token exchange)
