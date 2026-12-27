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
- **7 Catalog** (ADR 0027) — catalog as code (`<component>/mcp-server.yaml`, `tenants/contoso/tools/<server>.yaml`, inventory) generates the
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
- **11a Composable agents** (ADRs 0039–0041) — an agent is a recipe in its catalog file (model,
  skills, tools, other agents); a skill brings its instructions and tools; a hosted agent calls
  another as a tool, as the same user, one level deep; agents sign in to Keycloak with their pod's
  service-account token; the hub portal's builder opens one PR per agent.
- **11b Design tool (Penpot)** (ADR 0044) — contoso-coder reads fake Contoso designs from Penpot's
  free cloud through our read-only MCP server behind `/mcp`, with one service token pinned to one
  team; the design file is generated from Git.
- **13 Guardrails** (ADR 0043) — prompt guards on every provider model reject cards, IBANs and
  DNI/NIE and mask phone numbers; the fail-closed guard webhook masks personal emails (work
  addresses kept) and withholds tool results carrying a prompt injection.
- **13b Workflows** (ADRs 0042, 0045) — workflows as code in `tenants/contoso/workflows/`: chat, schedule
  and signed Jira webhook triggers; approval steps by a different person with the step's role,
  later steps run as the approver; run history in the hub portal and on `/mcp`; a portal builder.
- **13c Platform roles** (ADR 0046) — Keycloak holds people and groups; `tenants/contoso/roles.yaml` maps
  groups to tools, agents and workflows and generates the gateway's rules; contoso-hr decides rows from
  its own data plus `groups`; the hub portal edits roles, one PR each, with no realm change.
- **13f Visual workflow builder** — the hub portal draws a workflow on a canvas of slots from catalog
  parts, opens the existing ones, shows the flow in words and each step's error while you build, and
  opens one PR; no model helps, the guided form was clear enough. People decide on waiting runs and
  see their own in the web chat's Approvals or with `lab approvals`.
- **13g Public demo** — `lab.xmunoz.dev` walks through one invented question (login, token exchange,
  guardrail, tool call, answer) as Marta and as Ana, animated without a script; tools, groups and
  answers are computed from Git, so the page can't promise access a role lacks.
- **13h Delivery hardening** (ADRs 0047, 0048, 0049, 0050) — `main` takes changes only through PRs with green
  checks; secret scanning and push protection; actions pinned by SHA, updates by Renovate; every unit
  test gates the PR; authorization paths wait for the owner; a hosted-agent run that read untrusted
  content and private data loses its write and egress tools; role rules and network flows proven by unit
  tests, a sharded nightly; vertical slices with a checked boundary, one authored file per hosted agent,
  in-cluster tools registered from their own slice.

## Next
- **13d Headroom** — the collector adds pod memory and CPU use (kubelet stats, metadata only) to
  Grafana Cloud with a dashboard of use against limits; limits and requests are cut to measured
  peaks plus a margin until headroom is back at 1.5 GB. Web search stays in the cluster as it is.
  Like Azure Advisor right-sizing.
  *Verify:* the dashboard shows every lab pod's use and limit; the limits table in
  `docs/architecture.md` totals ≤ 5 GiB; `vm-smoke` stays green with no OOM kill for a week.
- **13e Persistent state** — one small Postgres (own namespace, a database and login per service,
  its own limits) holds runtime data: contoso-hr keeps absences, employees and salary
  bands there. `tenants/contoso/systems/fake-contoso` stays in Git as seed data, loaded by an idempotent
  Job that fills only empty tables, on a new install and in e2e. The workflow runner's history stays on
  its own volume. Like a system of record behind its API, with Git holding only the platform.
  *Verify:* a leave booked through a workflow survives a contoso-hr restart; a fresh install
  serves the seed data; a re-run of the seed Job changes nothing; contoso-hr's login can't change
  salary bands or open another service's database.
- **16 Feedback loop** — the web chat's thumbs (stored by Open WebUI with the turn, kept 30 days) are
  read with one command on the VM; a laptop command turns a thumbs-down into a golden-set case once the
  owner writes the right answer and merges it by PR. No new pod. Like thumbs feedback in Copilot Studio.
  *Verify:* a thumbs-down appears in the list and another user can't read it; a kept case runs from the
  laptop and holds no name or chat; a rating older than 30 days is gone.
- **17 Orchestrator and human hand-off** — model `contoso` hands a request, with the conversation, to the
  hosted agent that fits, chosen by a small model among those the person may call; a golden set scores the
  choice and its cost. An agent's call to a tool that needs approval is parked with the workflow runner and
  runs as the approver; the person asks the agent how it went. One small pod. Like a Copilot Studio
  orchestrator with approvals.
  *Verify:* Marta's coding request reaches contoso-coder, Ana's does not; Marta's leave, asked for in a
  chat, is booked only after Luis approves, and she can't ask in someone else's name.
- **18 Attack tests** — a laptop command attacks the hosted agents with real models and played tools: hidden
  instructions in what a tool returns, then tricks by the person in the chat. Each attack is resisted, stopped by a
  named defence or breached, and has a harmless twin that must still work. A run
  that has read HR data has no web tools. No pod. Like Azure's AI Red Teaming Agent.
  *Verify:* a table of real runs with no breach, or each breach fixed or accepted in writing; an agent that refuses
  everything fails.

## Later
Platform layers that enterprise agent platforms (Wonderful, Cohere North) have and the lab lacks.
Channels stay OpenCode + web chat; one tenant (Contoso). Headroom is about 0.5 GB today, under the
1.5 GB target (limits 6.0 GiB + OS ~1.5 GB): 13d makes room before 13e and 15 add pods.
- **15 Retrieval** — `contoso-docs` MCP server: fake documents in `tenants/contoso/systems/fake-contoso/docs` with
  allowed roles in front matter, indexed from Git by a Job, embeddings through a new gateway alias
  `embed`, pgvector in 13e's Postgres (its own database). Search filters by the caller's roles
  before ranking; answers cite the document.
  *Verify:* Marta's search finds a manager-only policy; Ana's same query does not; the answer
  names its source.
