# jira-digest

Unattended agent (kagent `Agent`, Go runtime) that answers Jira questions over A2A as its own
identity, like a Foundry agent with a managed identity and an app role. Deps: `kagent`,
`mcp-gateway`, `keycloak`.

- A2A: `http://kagent-controller.agents:8083/api/a2a/agents/jira-digest/` (see `platform/agent-runtime/kagent`).
- Models and tools: `ModelConfig jira-digest-model` (alias `fast`) and `RemoteMCPServer
  jira-digest-mcp` → the token proxy → `lab-gateway` listener `http`. The proxy (nginx + njs)
  gets the client-credentials token of `jira-digest-agent` (role `agent-jira-digest`, 5 min,
  cached until 30 s before expiry) and sends it on every call; no token is stored. The gateway
  allows that role `searchJiraIssuesUsingJql` and `getJiraIssue` only
  (`tenants/contoso/tools/atlassian-rovo.yaml`); `platform/catalog/mcp.py` writes the Agent's `toolNames` from it.
- Network: only the agent pod (`kagent=jira-digest`) reaches the proxy; the proxy reaches
  `lab-gateway`'s listener `http` and Keycloak only. Tool discovery is off
  (`kagent.dev/discovery: disabled`), so the controller never calls the proxy.
- Traces: its model and tool spans on `lab-gateway` carry the agent's service-account `sub`.
- Limits: the gateway's agent budget (`platform/ai-gateway/agentgateway` `agent-budget.yaml`, per `sub`), and
  a run cap in the proxy: parallel tool calls off, and a model request with 8 tool results since
  the last user message gets "Stopped: … limit of 8 tool calls" without reaching the model
  (kagent 0.10.7 has no step cap).
- Catalog: owner, tier and AI Act fields in `tenants/contoso/agents/inventory.yaml` (`manifest:` points here).

## Gotchas

- kagent runs `auth.mode: unsecure`: any `lab.ai/a2a-client` pod can create an Agent with the
  label `kagent=jira-digest`, or read this Secret, and so act as this agent: at most its two
  read-only Jira tools (owner-accepted until kagent runs behind trusted-proxy).
- e2e: the model mock calls a tool only when the prompt says "use <tool>" (each turn if it also
  says "again and again"); the token budget is 300 a day; the Rovo stand-in serves
  `tenants/contoso/systems/fake-contoso/jira.json` for JQL with `project = X` and `status != Done`. A smoke run
  spends ~60 of the agent's tokens (refill 15 an hour): `e2e.sh --reuse` drains it after ~5 runs.

**Secret** (owner, ns `agents`): `jira-digest-agent-client` (`client-secret`), the same value as
in `identity` (steps: `platform/identity/keycloak/README.md`).

Docs: https://kagent.dev/docs/kagent (0.10.x); `RemoteMCPServer`: kagent-crds 0.10.7 CRD;
njs `ngx.fetch`: https://nginx.org/en/docs/njs/reference.html
