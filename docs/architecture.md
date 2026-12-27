# Architecture

What is deployed now. Decisions and history: `docs/adr/`, PRs.

**Goal:** a miniature enterprise AI platform (hub and spoke) to learn each layer hands-on.
Constraints: €0, fake data only, one 4 vCPU / 8 GB VM (k3s), a Windows + WSL2 laptop.

## Overview

Every lab namespace is default-deny (DNS only) with
Pod Security `baseline`; each arrow is an allow policy shipped with its component.
`docs/flows.yaml` lists every allowed flow; `check.sh` fails when the policies differ from it.

```mermaid
flowchart LR
  subgraph laptop["Laptop"]
    oc["OpenCode<br/>coder · fast · judge · contoso · contoso-assistant"]
    lab["lab CLI<br/>login · proxy :8089 · tunnel (fallback)"]
  end
  ph["Phone browser"]

  subgraph vm["VM · k3s · Flux pulls main"]
    subgraph platform["platform"]
      gr["guardrails webhook<br/>mask PII · withhold injections"]
      gw["lab-gateway (agentgateway)<br/>model aliases + failover · /mcp<br/>JWT auth · CEL tool allowlist"]
      pgw["public-gateway<br/>:443 TLS · only public entry"]
    end
    subgraph identity["identity"]
      kc["Keycloak + Postgres<br/>realms lab-admin · contoso"]
    end
    subgraph agents["agents"]
      owui["Open WebUI"]
      ka["kagent<br/>A2A from labelled agents pods"]
      jd["jira-digest agent<br/>+ token proxy (own identity)"]
      ca["hosted agents<br/>contoso (router) · contoso-assistant · contoso-coder<br/>(user's identity)"]
      wf["workflows runner<br/>chat · timer · Jira webhook<br/>approvals · run history"]
    end
    hub["portal: hub portal<br/>oauth2-proxy + app · forms open PRs"]
    hr["tools: contoso-hr MCP<br/>own token · rows by user"]
    ws["tools: web-search MCP + SearXNG"]
    pp["tools: penpot-mcp<br/>own service token"]
    otel["observability: OTel collector"]
  end

  subgraph saas["SaaS (free)"]
    llm["Groq · Gemini · OpenRouter"]
    atl["Atlassian (fake data)<br/>Rovo MCP · Jira webhooks"]
    gh["GitHub<br/>user's token, coder/ branches"]
    graf["Grafana Cloud"]
  end

  oc --> lab -- "api.lab + contoso JWT" --> pgw -- "listener http" --> gw
  lab -- "login (PKCE)" --> pgw
  ph -- "HTTPS" --> pgw --> kc
  pgw -- "contoso login" --> owui -- "contoso JWT (models, web)" --> gw
  gw -- "every model call (fail closed)" --> gr
  gw --> llm
  gw -- "read-only token, 6 tools" --> atl
  gw -- "token exchange" --> hr
  hr -- "JWKS" --> kc
  gw -- "no credential" --> ws
  gw -- "contoso-coder only" --> pp
  gw -- "JWKS" --> kc
  gw -- "traces · metrics" --> otel --> graf
  ka -- "chat key" --> gw
  jd -- "own token, 2 Jira tools" --> gw
  jd --> kc
  gw -- "model contoso-assistant (exchanged token)" --> ca
  ca -- "exchange (OBO)" --> kc
  ca -- "user's token: coder, /mcp" --> gw
  gw -- "contoso-coder only" --> gh
  gw -- "model workflow-name · workflows MCP" --> wf
  atl -- "signed POST /hooks/name" --> pgw --> wf
  wf -- "as the user or its own client" --> gw
  pgw -- "hub.lab, lab-admin login" --> hub
  hub -- "redeem, JWKS" --> kc
  hub -- "token use (read-only)" --> graf

```

## Components → enterprise equivalent

| Component | What it does | Enterprise equivalent |
|---|---|---|
| `infra/k3s` | Namespaces, quotas, LimitRanges, PSA, default-deny | Landing zone guardrails |
| `platform/ai-gateway/agentgateway` | `lab-gateway`: aliases `coder`/`fast`/`judge` → failover chains; `/mcp`; JWT on `http` and `web`, static key on `chat` | AI gateway (APIM AI Gateway) |
| `platform/ai-gateway/guardrails` | Guard webhook on every model call (`FailClosed`): personal email addresses masked in prompts and tool results (work addresses kept), secrets in tool results hidden, tool results with a prompt injection replaced by a placeholder | Azure AI Language PII and Prompt Shields behind APIM |
| `platform/ai-gateway/mcp-gateway` | `/mcp` federates Rovo (credential injected, tenant bound), contoso-hr (token exchanged), GitHub (the user's own token, contoso-coder only; writes only to `coder/` branches, never merge), web-search and Penpot (its own service token, contoso-coder only); servers in the cluster register from their own slice, by their Service's labels; 19 read and 4 write tools | MCP gateway, PEP |
| `tenants/contoso/systems/contoso-hr` | Our MCP server: validates `aud: contoso-hr` tokens, filters HR rows by user | API behind Entra OBO, data-level authz |
| `platform/tools/web-search` | Our MCP server: `web_search` over an in-cluster SearXNG (≤ 5 short results) and `web_fetch` of one public page (text ≤ 8000 chars, no private addresses), labelled untrusted | APIM in front of a search API (Bing grounding) |
| `tenants/contoso/tools/penpot-mcp` | Our MCP server: three read-only tools over one pinned Penpot team (`list_designs`, `get_design`, `get_design_tokens`), labelled untrusted; holds the one service token | APIM in front of a SaaS API with no user OAuth |
| `platform/edge/public-gateway` + `cert-manager` | Only public entry, Let's Encrypt TLS, `auth.lab`, `code.lab`, `hub.lab`, `api.lab`, `lab.xmunoz.dev` (+ `auth.lab/eval`) | Front Door / App Gateway |
| `platform/experience/open-webui` | Hosted chat, aliases only, no code exec | Copilot / ChatGPT Enterprise UI |
| `platform/identity/keycloak` | IdP: `lab-admin` (owner), `contoso` (fake users, groups; users link GitHub, whose token Keycloak stores for `contoso-coder` only) | Entra ID (+ APIM credential manager) |
| `platform/observability/observability` | OTel collector → Grafana Cloud (traces, metrics, gateway audit logs, pods' memory and CPU; agent activity and headroom dashboards in Git), metadata only | Azure Monitor / App Insights |
| `platform/agent-runtime/kagent` (+ `kagent-crds`) | Runtime for unattended agents: `Agent` objects become pods answering A2A via the controller; models via `lab-gateway` | Foundry Agent Service |
| `tenants/contoso/agents/jira-digest` | Unattended agent (kagent) answering Jira questions over A2A with two read tools, calling models and `/mcp` as itself through a token proxy | Foundry agent with a managed identity |
| `platform/agent-runtime/hosted-agents` | Hosted agents (`contoso-assistant`; `contoso-coder` for role `developer`, web tools, GitHub reads and PRs from `coder/` branches, fetches the user's linked GitHub token per run and sends it on `/mcp` only): one runtime, one Deployment and Keycloak client per agent, generated from the catalog (`platform/catalog/hosted.py`); `/v1/chat/completions` taking the user's `aud: <agent>` token, exchanged at Keycloak for their gateway token; its one authored file `tenants/contoso/agents/<name>.yaml` holds model, tools, prompt and the groups that may call it; caller's prompt and tools dropped (its `agent_tools: {"<server>": false}` narrows them), `agents: [...]` there lets one call another hosted agent as the same user (`ask_<agent>`, one level), a tool-call cap per agent; model `contoso` routes: it hands the conversation to one agent with a `when` line that the user may call. The `workflows` runner serves `tenants/contoso/workflows/` (chat, timer and signed Jira webhook triggers; tool, agent, `if` and approval steps; an approval waits for another person with the step's role, later steps run as the approver; run history on a PVC) | Foundry Agent Service with OBO; Copilot Studio agent flows / Logic Apps |
| `platform/experience/hub-portal` | Owner-only admin site at `hub.lab`: agents (model, tools, identity, budget), MCP catalog by role, costs per caller and model alias (Grafana + price table), its `portal/` PRs with checks and diffs (GitHub App), status (Flux objects, main's `vm-smoke` and Edge check), recent gateway calls (audit records, Grafana Logs); forms (agents' and users' token budgets, a role on a tool, a new platform role, build a hosted agent) open PRs, no cluster write (ADR 0029) | Internal developer portal (Backstage) / Azure AI Foundry views |
| `platform/experience/landing` | Public home at `lab.xmunoz.dev`: every site, who can open it, contoso users with their roles, sites and tools, and a walkthrough of one request; one static page generated from `sites.yaml`, the realm and the catalog (ADR 0034) | Intranet apps page |
| `platform/delivery/flux` | Pulls `main`, applies everything | AKS GitOps (Flux) |
| `clients/lab`, `clients/opencode` | Laptop golden path: setup, login, token proxy to `api.lab` (SSH tunnel as fallback), deciding workflow approvals | `az login` + managed settings |
| `tenants/contoso/`, `platform/catalog/` | Agents, skills, MCP servers (generate gateway config); golden sets with rule checks (incl. what each role may see) + LLM judge (`judge` alias, calibrated against owner labels), run from the laptop or as CI's eval identities (check `evals` checks that path, without model calls, on PRs that can change answers) | API Center / Backstage catalog (APIOps); evaluators (Foundry evaluations), release gates |

## Key flows

- **Model call:** OpenCode → `lab proxy` (adds Marta's JWT) → `api.lab` → public-gateway → `lab-gateway` `http` →
  alias chain. A 429/5xx/30 s timeout evicts the model 30 s and the retry lands on the next
  priority. Spans carry alias, provider model, tokens and the caller's `sub`
  (`enduser.pseudo.id`); never prompt text (ADR 0014).
- **Tool call:** the hosted `contoso-assistant` (OpenCode's agent and the web chat's default model) → `/mcp` → JWT validated and dropped → `cloudId` forced, CEL
  tool rules by role → Rovo with the gateway's read-only token (ADRs 0019, 0020). Sent once:
  `/mcp` has no gateway retry (tool calls may not be idempotent).
- **Phone chat (ADRs 0026, 0031):** `code.lab` → public-gateway → Open WebUI, which signs the
  user in to realm `contoso` → models on `lab-gateway` `web` with the user's own token; default
  model `contoso-assistant` (the hosted agent calls `/mcp` as the user). Open WebUI has no path
  to `/mcp`.
- **OBO (ADR 0025):** for contoso-hr tools the gateway exchanges the validated user token
  (RFC 8693, client `lab-gateway-exchange`) for an `aud: contoso-hr` one; the server validates
  it and filters rows by subject. `lab-mcp` is FailOpen: a target down hides its tools. CEL
  rules on the token's `groups` (platform roles of `tenants/contoso/roles.yaml`, ADR 0046) hide and block tools per user (`employee`: Rovo reads, own
  absences, `web_search`, `web_fetch`; `manager`/`hr`: team absences; `hr`/`finance`: salary bands;
  realm role `agent-jira-digest`: Jira search and read only).
- **Hosted agent (ADR 0032):** client → model `contoso-assistant` on listener `http`, `web` or `eval`
  with the user's `lab-gateway` token → the proxy exchanges it at Keycloak (client
  `lab-gateway-exchange`) and sends only the user's `aud: contoso-assistant` token to the
  agent → Keycloak exchange (client `contoso-assistant`, signed in by its pod's service-account token) → the user's
  `aud: lab-gateway, lab-gateway-exchange` token → model `coder` and `/mcp` on listener `http`
  (contoso-hr's exchange follows as in OBO). Only the `lab-gateway` proxy reaches the agent.
  `lab-gateway`'s 30 s backend timeout covers the whole agent run (headers come at its end).
  The agent reports zero usage: the budget counts its inner model calls once. A run that has read untrusted
  content and private data loses its write and web tools (Rule of Two, ADR 0048); one that has read HR data loses them at once (ADR 0053).
- **Router (ADR 0051):** model `contoso` → its pod exchanges the user's token like any hosted agent → model `fast`
  picks among the agents the user's `groups` allow (or asks one question) → model `<agent>` on listener `http` with the
  user's token and the whole conversation, streamed back under a line naming the agent.
- **Workflow (ADRs 0042, 0045):** from chat, model `workflow-<name>` with the user's token → the
  runner exchanges it for theirs and runs each step as the user (403 without the workflow's role);
  a timer or a signed Jira webhook runs as the runner's client `workflows`. An approval step parks
  the run; a different person with the step's role approves in the web chat (model `workflow-approvals`,
  which the runner answers itself) or through the `workflows` MCP server on `/mcp`, and later steps run as the approver. Every run (requester, approver, each step) is kept
  in the run history. An agent asks the same way: contoso-assistant's `request_leave` on `/mcp` parks a `leave-request`
  run for the signed-in user, who can't name anyone else (ADR 0052); its `my_runs`
  says how that user's requests went.
- **Agent identity:** an unattended agent calls `/mcp` as itself: client-credentials token of its
  own confidential client (`jira-digest-agent`, role `agent-jira-digest`), like an Entra service
  principal with an app role. No user token, no OBO. The `jira-digest` agent gets it through its
  token proxy in `agents` (client credentials per call, cached; no token in a Secret) for both its
  model and tool calls; only the agent pod reaches the proxy. Agent budgets key on that `sub`:
  60 `/mcp` requests a minute and a daily model token bucket (`agent-budget.yaml`), then 429 (users
  get one daily bucket per `sub` too, shared by OpenCode and the web chat; a default plus per-username overrides); the
  proxy turns parallel tool calls off and ends a run at 8 tool calls.
- **CI evals (ADR 0030):** GitHub-hosted CI → `auth.lab/eval` → public-gateway → `lab-gateway`
  listener `eval` (8081): Strict JWT, only clients `eval-ci-employee` / `eval-ci-hr` (client
  credentials, groups `employee` / `hr`+`employee`), else 403; models and `/mcp` with the role's
  tools; a daily token budget per identity (`eval.yaml`), then 429. Model `contoso-assistant`
  is there too; its inner `coder` and `/mcp` calls go to `http` as the eval identity.
- **A2A (kagent):** an `agents` pod labelled `lab.ai/a2a-client` → `kagent-controller:8083`
  `/api/a2a/agents/<agent>/` (no auth in 0.10.x: the NetworkPolicy is the boundary) → agent pod →
  `lab-gateway` `chat`. No other namespace reaches the controller or the agent pods.

## Network and access

- **Public:** only `public-gateway` (LoadBalancer :80/:443). The internet reaches `lab-gateway`'s
  `http` listener at `api.lab` (contoso users' tokens) and its `eval` listener at `auth.lab/eval`
  (CI's eval identities, ADR 0030). POST `api.lab/hooks/<name>` reaches the workflow runner's hook port 8082 (no JWT: an HMAC signature with Secret `workflow-<name>-hook`). Keycloak's admin console and realm `master` are at `auth.lab/admin`
  (TOTP, brute-force lockout; ADR 0033). A fallback gateway path and Keycloak's Service are on
  loopback-only NodePorts 30080/30081, reached over the owner's SSH tunnel.
- **Internet egress (public :443 only):** gateway proxy, OTel collector, hub portal (Grafana Cloud, GitHub), web-search and its SearXNG (web_fetch also :80), penpot-mcp,
  Keycloak (GitHub, identity provider `github`), cert-manager, Flux source-controller (+ :22).
- **Cross-namespace callers** carry the label the target admits: `lab.ai/keycloak-client`,
  `lab.ai/chat-client`, `lab.ai/gateway-client`, `lab.ai/gateway-chat-client`,
  `lab.ai/gateway-web-client`, `lab.ai/gateway-mcp-client`, `lab.ai/otel-client`.
- **Kubernetes identities:** Flux kustomize/helm controllers (cluster-admin), kagent controller
  (Roles in `agents` only), `lab-inspector` (view, no Secrets), `lab-smoke` (verify agent, read-only).

## Delivery

```mermaid
flowchart LR
  pr["claude/ or portal/ PR"] --> ci["CI: check · e2e on k3d · guard"]
  ci -- "guarded path" --> own["owner: human-approved"] --> m
  ci -- "green" --> m["Automerge"] --> flux["Flux on VM pulls main"]
  flux --> v["verify agent: Flux Ready?"]
  v -- "yes" --> ok["vm-smoke ✓ · Edge check"]
  v -- "no (15 min)" --> bug["fix: issue"]
```

- Nothing in GitHub Actions can reach the VM. No smoke on the VM: Flux health is the signal
  (ADRs 0021, 0022). PR e2e deploys the changed components, and smokes them when the PR
  changes an authorization path (`authorization_paths` in `scripts/lib/guarded.sh`). Nightly `e2e --all`
  runs every component's core smoke on `main` when it changed; weekly `e2e --full` runs every check.
- Flux reverts drift on fields it set; it keeps fields it never set.

## Resources (VM, 8 GB)

Generated from the vm renders by `scripts/check.sh` (do not edit). Plus: OS + k3s ~1.5 GB;
headroom target ≥ 1.5 GB. Namespace quotas: `infra/k3s/manifests/`.

<!-- generated:resources -->
| Component | Containers (memory request / limit) | Limits total |
|---|---|---|
| platform/agent-runtime/hosted-agents | contoso 32Mi/96Mi, contoso-assistant 32Mi/96Mi, contoso-coder 32Mi/96Mi, github-issuer 32Mi/96Mi, workflows 32Mi/96Mi | 480 MiB |
| platform/agent-runtime/kagent | kagent-controller 96Mi/256Mi, kagent-postgresql 64Mi/192Mi | 448 MiB |
| platform/ai-gateway/agentgateway | agentgateway 64Mi/192Mi, lab-gateway 64Mi/256Mi | 448 MiB |
| platform/ai-gateway/guardrails | guardrails 32Mi/64Mi | 64 MiB |
| platform/delivery/flux | helm-controller 64Mi/384Mi, kustomize-controller 96Mi/384Mi, source-controller 64Mi/256Mi | 1.00 GiB |
| platform/edge/cert-manager | cert-manager-cainjector 48Mi/128Mi, cert-manager 64Mi/128Mi, cert-manager-webhook 32Mi/64Mi, cert-manager-startupapicheck 32Mi/64Mi (Job) | 320 MiB |
| platform/edge/public-gateway | public-gateway 64Mi/256Mi | 256 MiB |
| platform/experience/hub-portal | hub-portal/oauth2-proxy 32Mi/64Mi, hub-portal/portal 64Mi/160Mi | 224 MiB |
| platform/experience/landing | landing 16Mi/32Mi | 32 MiB |
| platform/experience/open-webui | open-webui 384Mi/640Mi | 640 MiB |
| platform/identity/keycloak | keycloak/wait-for-postgres 16Mi/32Mi, keycloak/keycloak 512Mi/1Gi, keycloak-postgres 64Mi/256Mi, keycloak-master-frontend-url 16Mi/32Mi (Job), keycloak-realm-contoso 48Mi/48Mi (Job) | 1.28 GiB |
| platform/observability/observability | otel-collector 64Mi/128Mi | 128 MiB |
| platform/tools/web-search | searxng 160Mi/256Mi, web-search 80Mi/160Mi | 416 MiB |
| tenants/contoso/agents/jira-digest | jira-digest-token-proxy 16Mi/32Mi | 32 MiB |
| tenants/contoso/systems/contoso-hr | contoso-hr 96Mi/192Mi | 192 MiB |
| tenants/contoso/tools/penpot-mcp | penpot-mcp 64Mi/128Mi | 128 MiB |
| **All** (excl. Jobs) | | **6.00 GiB** |
<!-- /generated -->

## Versions

Generated by `scripts/check.sh` (do not edit). The agentgateway proxy image is the controller's
version (v1.8.1). Test tooling: `scripts/install-tools.sh`. OpenCode: `clients/opencode/VERSION`.
Provider model IDs: `platform/ai-gateway/agentgateway/manifests/models.yaml`.
Updates: Renovate (`renovate.json`) opens weekly grouped PRs for actions, images, charts and pip
locks; the owner merges them. Test tooling, k3s, Flux and OpenCode
are bumped by hand.

<!-- generated:versions -->
| Component | Chart | Images |
|---|---|---|
| k3s | – | v1.36.5+k3s1 |
| platform/agent-runtime/hosted-agents | – | `python:3.13.18-slim` |
| platform/agent-runtime/kagent-crds | `kagent-crds` 0.10.7 | – |
| platform/agent-runtime/kagent | `kagent` 0.10.7 | `docker.io/library/postgres:18.6-alpine3.23`, `ghcr.io/kagent-dev/kagent/controller:0.10.7` |
| platform/ai-gateway/agentgateway-crds | `agentgateway-crds` v1.8.1 | – |
| platform/ai-gateway/agentgateway | `agentgateway` v1.8.1 | `cr.agentgateway.dev/controller:v1.8.1` |
| platform/ai-gateway/guardrails | – | `python:3.13.18-slim` |
| platform/delivery/flux | – | `ghcr.io/fluxcd/helm-controller:v1.7.1`, `ghcr.io/fluxcd/kustomize-controller:v1.10.1`, `ghcr.io/fluxcd/source-controller:v1.10.1` |
| platform/edge/cert-manager | `cert-manager` v1.21.3 | `quay.io/jetstack/cert-manager-cainjector:v1.21.3`, `quay.io/jetstack/cert-manager-controller:v1.21.3`, `quay.io/jetstack/cert-manager-startupapicheck:v1.21.3`, `quay.io/jetstack/cert-manager-webhook:v1.21.3` |
| platform/experience/hub-portal | – | `ghcr.io/xmunozdev/hub-portal:0.18.47`, `quay.io/oauth2-proxy/oauth2-proxy:v7.15.6` |
| platform/experience/landing | – | `nginxinc/nginx-unprivileged:1.30.6-alpine` |
| platform/experience/open-webui | – | `ghcr.io/open-webui/open-webui:v0.13.3-slim` |
| platform/identity/keycloak | – | `curlimages/curl:8.22.0`, `postgres:18.6-alpine3.24`, `python:3.13.18-slim`, `quay.io/keycloak/keycloak:26.8.2` |
| platform/observability/observability | `opentelemetry-collector` 0.178.2 | `otel/opentelemetry-collector-k8s:0.163.2` |
| platform/tools/web-search | – | `ghcr.io/xmunozdev/web-search:0.2.2`, `searxng/searxng:2026.11.9-57ff753ad` |
| tenants/contoso/agents/jira-digest | – | `nginxinc/nginx-unprivileged:1.30.6-alpine` |
| tenants/contoso/systems/contoso-hr | – | `ghcr.io/xmunozdev/contoso-hr:0.4.1` |
| tenants/contoso/tools/penpot-mcp | – | `ghcr.io/xmunozdev/penpot-mcp:0.1.1` |
<!-- /generated -->

## Open questions

- Which agentgateway features are OSS vs Enterprise (gateway-issued OBO with `act`)?
- Does OpenCode emit useful OTel traces? Its built-in web search (Exa) still bypasses the gateway
  outside `contoso-assistant` (the hosted agent, which uses only `web_search`/`web_fetch` on `/mcp`).
- Catalog → OpenCode sync: `arctl configure` doesn't list OpenCode (P7).
- Do Atlassian Free plans support space-level restrictions?
