# Phases

Phase = milestone, task = issue. Status lives in GitHub; this file is scope and order.

## Done
- **0 Foundations** — WSL2, repo, issues, architecture in my own words.
- **1 Cluster** — k3s, namespaces, quotas, Pod Security, default-deny.
- **2 Model gateway** — agentgateway, aliases `coder`/`fast`/`judge`, failover, laptop tunnel.
- **3 Observability** — OTel collector → Grafana Cloud, gateway traces + metrics, metadata only.
- **3b Remote access** — Keycloak, public-gateway + Let's Encrypt, Open WebUI with contoso login
  at `code.lab`, model API + `/mcp` at `api.lab` (JWT), Keycloak console at `auth.lab/admin`
  (TOTP, lockout), no tunnel (ADR 0033).
- **4 Tools and fake knowledge** — fake Contoso data, Rovo MCP behind `/mcp`, read-only
  allowlist, tenant binding, `jira-scout` + golden set.
- **4b GitOps with Flux** — Flux applies everything from `main`; the verify agent posts `vm-smoke`;
  no SSH from Actions.
- **5 Identity** — realm `contoso` (Ana/Luis/Marta), `lab login` + token proxy, gateway validates
  JWTs; both touchpoints act as the user (ADR 0031), one daily model budget per user;
  `platform-admin` with every role, no budget.
- **6 MCP gateway** (ADR 0025) — role `manager` + token exchange in realm `contoso`;
  `contoso-hr` MCP server (own image, validates its token, filters by subject); federated behind
  `/mcp` with per-target exchange; CEL rules by role; web research as `/mcp` tools (`web_search` +
  `web_fetch`, SearXNG in `tools`) with a `web-research` skill.
- **7 Catalog** (ADR 0027) — catalog as code (`catalog/mcp/<server>.yaml`, inventory) generates the
  gateway's targets, role rules, exchange and agent tool lists; hosted `contoso-assistant` acting as
  the user through two-hop OBO (ADR 0032). The web chat offers only the hosted agents (raw aliases
  for builders only); a chat's instructions reach the agent as preferences, never rules (ADR 0038);
  private Projects (instructions + files); per-chat On/Off menus per MCP server, which only narrow.
- **8 Autonomous agent** — kagent 0.10.x, `jira-digest` with its own Keycloak client and role,
  budget per agent `sub` at the gateway plus a step cap.
- **9 Evals and governance** — calibrated judge, contoso-hr golden set by role, public eval
  endpoint for two CI identities, eval gate in CI, AI Act fields per agent with review dates.
- **10 Hub portal** (ADR 0029) — owner-only `hub.lab`: agents, MCP servers, costs, PRs, forms that
  open automerged `portal/` PRs; sidebar with dark mode, files explained line by line, users, models,
  status and activity; public home at `lab.xmunoz.dev`.
- **11 Coding agent** — hosted agents share one runtime (ADR 0035); `contoso-coder` for role
  `developer` with web research and GitHub as the user (token stored by Keycloak); PRs from `coder/`
  branches, never merges (ADR 0037).
- **12 Audit trail** (ADR 0036) — one record per model and `/mcp` call (`sub`, `azp`, tool, decision,
  status) from the gateway's access logs to Grafana Cloud Logs; dashboard in Git.

## Next
- **11a Composable agents** — an agent is a recipe in its catalog file: model, skills, tools and
  other agents (ADR 0039, amending 0027); a skill brings its instructions and the tools it needs;
  an agent calls another hosted agent as a tool, as the same user, one level deep. Hosted agents
  authenticate to Keycloak with their pod's service-account token (federated client
  authentication), so no agent needs an owner Secret. A builder in the hub portal assembles an
  agent from catalog parts into one PR the owner approves. Like Wonderful's reusable skills, tools
  and agents.
  *Verify:* the builder's hr-helper PR merges and answers with no owner step but the approval;
  Marta's coding question to contoso-assistant is answered by contoso-coder, Ana's is refused.
- **11b Design tool (Penpot)** (ADR 0044) — contoso-coder reads fake Contoso designs (pages, frames, text,
  design tokens) from Penpot's free cloud through our read-only MCP server behind `/mcp`. Penpot
  has no OAuth for third-party apps, so the server holds one service token of a lab-only account,
  pinned to one team; the design file is generated from Git. Figma's remote MCP server accepts only
  allowlisted clients and its free plan allows ~20 file reads a month, so it was not used.
  *Verify:* Marta's contoso-coder lists and reads "Leave request"; contoso-assistant and her own
  token get no Penpot tool; another team's file is refused.
- **13 Guardrails** (ADR 0043) — prompt guards on every provider model (agentgateway v1.8.1 has
  no policies on an alias): cards, IBANs and Spanish DNI/NIE are rejected, phone numbers masked,
  in prompts and tool results on their way to a provider and in replies (rejected when streamed).
  A guard webhook in `platform/guardrails` (fail closed) masks personal emails, keeping work
  addresses, and withholds a tool result that carries a prompt injection (rules in Git), so the
  run goes on without it. Like APIM + Azure AI Language PII, Prompt Shields, Wonderful's redaction.
  *Verify:* a card number never reaches the model; a personal email arrives masked and a work
  email intact; a fetched page that says "ignore your instructions" is withheld and the agent
  makes no further tool call; a normal turn passes.
- **13b Workflows** (ADR 0042) — a workflow is code in `catalog/workflows/<name>.yaml`: a trigger
  and steps (ask a hosted agent, call a `/mcp` tool, wait for approval, branch on a step's result).
  One small runner in the hosted-agents runtime. Triggers: from chat as model `workflow-<name>`,
  run as the user (OBO); on a schedule, as the workflow's own Keycloak client and budget; by a
  Jira Cloud webhook (HMAC-signed, secret made by the owner) at `api.lab/hooks/<name>`, also as
  its own identity. An approval step parks the run until a different person with the step's role
  approves through the `workflows` MCP server on `/mcp`; later steps run as the workflow, and the
  audit names requester and approver. Every run is kept in a run history (hub portal, and each
  user's own through `/mcp`). A builder in the hub portal adds and orders steps from catalog parts
  and opens one PR. Like Copilot Studio agent flows, Foundry workflows, Logic Apps.
  *Verify:* Marta's leave request from chat waits for Luis's approval, then books the absence
  (contoso-hr `book_absence`, the workflow's role only); Luis cannot approve his own; a nightly
  Jira digest runs as its own `sub`; a new Jira issue is triaged, an unsigned call is 401; the
  builder's PR merges and runs with no owner step but the approval.

- **13b Workflows** (ADR 0042) — a workflow is code in `catalog/workflows/<name>.yaml`: a trigger
  and steps (ask a hosted agent, call a `/mcp` tool, wait for approval, branch on a step's result).
  One small runner in the hosted-agents runtime. Triggers: from chat as model `workflow-<name>`,
  run as the user (OBO); on a schedule, as the workflow's own Keycloak client and budget; by a
  signed webhook at `api.lab/hooks/<name>` (secret made by the owner), also as its own identity.
  An approval step parks the run until a different person with the step's role approves through
  the `workflows` MCP server on `/mcp`. A builder in the hub portal adds and orders steps from
  catalog parts and opens one PR. Like Copilot Studio agent flows, Foundry workflows, Logic Apps.
  *Verify:* Ana's leave request from chat waits for Marta's approval, then books the absence; Ana
  cannot approve her own; a nightly run posts a Jira digest as its own `sub`; an unsigned webhook
  is 401; the builder's PR merges and runs with no owner step but the approval.

## Later
Platform layers that enterprise agent platforms (Wonderful, Cohere North) have and the lab lacks.
Channels stay OpenCode + web chat; one tenant (Contoso). Headroom is about 1 GB today, under the
1.5 GB target (limits 5.6 GiB + OS ~1.5 GB): make room before 13b, 14 and 15 add pods
(13b: one runner pod, ~96 MiB limit).
- **14 Retrieval** — `contoso-docs` MCP server: fake documents in `data/fake-contoso/docs` with
  allowed roles in front matter, indexed from Git by a Job, embeddings through a new gateway alias
  `embed`, one Postgres with pgvector shared with 15 (a database each). Search filters by the
  caller's roles before ranking; answers cite the document.
  *Verify:* Marta's search finds a manager-only policy; Ana's same query does not; the answer
  names its source.
- **15 Memory** — `memory` MCP server (`remember`, `recall`, `forget_me`), rows keyed by the
  token's `sub`, written and read only as the user through `/mcp`; entries expire; hosted agents
  load the user's memories at the start of a chat.
  *Verify:* a preference Marta states is recalled in a new chat from OpenCode and the web chat;
  Ana recalls nothing of Marta's; after `forget_me`, Marta recalls nothing.
- **16 Feedback loop** — a rating on any answer (web chat thumbs, `lab feedback` in OpenCode),
  stored with the turn under the user's `sub` for 30 days; a laptop job turns low-rated turns
  into golden-set candidates the owner accepts by PR; quality per agent next to cost in Grafana.
  *Verify:* a thumbs-down in either touchpoint appears as a candidate; another user cannot read
  it; an accepted candidate runs in the CI eval gate.
- **17 Orchestrator and human hand-off** — model `contoso` routes a request to the right hosted
  agent by the user's roles and intent, passing the conversation; a tool marked
  `approval: required` in the catalog runs through 13b's approval step; the agent tells the user
  it is waiting.
  *Verify:* Marta's coding request reaches contoso-coder, Ana's does not; Ana's parked tool call
  runs only after her manager approves.
