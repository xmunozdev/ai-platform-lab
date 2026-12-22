# kagent

Runtime for unattended agents (like Foundry Agent Service): `Agent` objects in `agents` become
pods that answer over A2A. Interactive agents stay in OpenCode (ADR 0003). Deps: `infra/k3s`,
`kagent-crds`, `agentgateway`.

- Chart 0.10.7: controller + bundled Postgres (sessions and tasks; 0.10.x has no other store).
  UI (no switch: 0 replicas), kmcp, kagent-tools, grafana-mcp and every sample agent are off.
  Roles in `agents` only.
- Models: ModelConfig `default-model-config` → `lab-gateway` listener `chat`, alias `fast`, key
  from Secret `lab-gateway-chat-key`. An Agent must add pod label
  `lab.ai/gateway-chat-client: "true"` (`spec.declarative.deployment.labels`) to get through. An
  agent with its own identity uses its own ModelConfig instead (`tenants/contoso/agents/jira-digest`).
- A2A: `http://kagent-controller.agents:8083/api/a2a/agents/<agent>/` (JSON-RPC
  `message/send`), from `agents` pods labelled `lab.ai/a2a-client=true` only. Agent pods (label
  `app=kagent`) admit only the controller.
- Traces: the model call is a `lab-gateway` span (metadata only). kagent's own tracing is off: its
  spans capture prompt text by default (ADR 0014).

## Gotchas (0.10.7)

- `Accepted=False` also means a transient error kagent retries: no Flux `failed:` expr on it.
- Every Agent in `agents` becomes a pod (default limit 1Gi, quota 2Gi): another component's e2e
  stand-in Agent sets `deployment.replicas: 0` and small limits (`platform/experience/hub-portal/e2e`).
- `controller.auth.mode: unsecure`: the API on 8083 trusts any caller. It can create Agents with
  any pod labels and env from any Secret in `agents`, so `lab.ai/a2a-client` (and every agent
  pod, which must reach 8083) is effectively admin of `agents`, Secrets included. Until it runs
  behind trusted-proxy: tools only through `lab-gateway` as the agent's own least-privilege
  identity (`tenants/contoso/agents/jira-digest`), and no code execution.
- The controller's Role reads and writes every core kind in `agents`, Secrets included; the model
  key reaches the agent as an env `secretKeyRef`.
- Listener `chat` prepends the catalog's assistant prompt to every request, ahead of the Agent's
  own system message.
- Agent pods default to 384Mi/1Gi: always set `deployment.resources`. Runtime `go` (default) is
  far lighter than `python`.
- The agent image is `ghcr.io/kagent-dev/kagent/golang-adk:0.10.7` (chart version), pulled on
  first use; it is not in any render.

**Secret** (owner, ns `agents`): `lab-gateway-chat-key` (`key`), for agents opted in to listener `chat`.

Docs: https://kagent.dev/docs/kagent (0.10.x); A2A: `go/core/internal/httpserver` at v0.10.7.
