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

## Next
- **13h Delivery hardening** — `main` takes changes only through PRs with green checks; secret
  scanning and push protection on; every unit test gates the PR; authorization paths (roles, MCP
  catalog, NetworkPolicies, the contoso realm, guardrail rules) wait for the owner; a hosted-agent
  run that read untrusted content and private data loses its write and egress tools (Meta's Rule
  of Two); role rules and network flows proven by unit tests, e2e kept to boundary contracts; one
  authored file per agent; actions pinned by SHA with Renovate. The repo is laid out in vertical
  slices: platform capabilities by namespace domain, Contoso's workloads and catalog content in
  `tenants/contoso/`; in-cluster tools register with `mcp-gateway` from their own slice; `check` rejects a cross-slice read outside contracts. Like a platform team's
  release gates, two-person rule on IAM changes, and platform/tenant repo boundaries.
  *Verify:* a direct push to `main` is refused; a PR breaking a hub-portal unit test fails before
  merge; a PR changing `tenants/contoso/roles.yaml` waits for `human-approved`; the nightly finishes in
  < 15 min; a new hosted agent is one authored file; a new in-cluster tool changes only its slice.

- **13c Platform roles** (ADR 0046) — Keycloak holds people and groups; tokens carry `groups`.
  `tenants/contoso/roles.yaml` defines each platform role (groups → tools, workflows) and
  generates the gateway's rules; systems of record decide data rules from their own data plus
  `groups`; the business realm roles go. The hub portal edits roles and opens one PR. Like Entra
  security groups mapped to app roles.
  *Verify:* a role added in the portal (group finance → `get_salary_bands`) lets Luis list the tool
  after its PR merges, with no realm change; a token whose groups map to no role gets no tool and
  no agent; Ana (`hr`) reads every team, Luis only his reports.

- **13d Headroom** — the collector adds pod memory and CPU use (kubelet stats, metadata only) to
  Grafana Cloud with a dashboard of use against limits; limits and requests are cut to measured
  peaks plus a margin until headroom is back at 1.5 GB. Web search stays in the cluster as it is.
  Like Azure Advisor right-sizing.
  *Verify:* the dashboard shows every lab pod's use and limit; the limits table in
  `docs/architecture.md` totals ≤ 5 GiB; `vm-smoke` stays green with no OOM kill for a week.
- **13e Persistent state** — one small Postgres (own namespace, a database and login per service,
  its own limits) holds runtime data: contoso-hr reads and writes it, and the workflow runner keeps
  its run history there. `tenants/contoso/systems/fake-contoso` stays in Git as seed data, loaded by an idempotent
  Job that fills only empty tables, on a new install and in e2e. Like a system of record behind
  its API, with Git holding only the platform.
  *Verify:* a leave booked through a workflow survives a contoso-hr restart; a fresh install
  serves the seed data; a re-run of the seed Job changes nothing; contoso-hr's login cannot read
  the runner's database.
- **13f Visual workflow builder** — the hub portal's workflow page becomes a canvas: drag steps
  from catalog parts (tool, agent, approval, condition), connect them, branch on a step's result,
  open an existing workflow to edit it, and see the catalog schema's errors live; the canvas
  writes the same `tenants/contoso/workflows/<name>.yaml` and opens one PR as the form does today. No new
  pod, no build step (a pinned, vendored library or plain JS). Like Copilot Studio's or Logic
  Apps' designer.
  *Verify:* a three-step workflow with an approval, built by dragging, merges and runs; a graph
  with a cycle or an approval without a role opens no PR; opening and saving an existing workflow
  gives an empty diff.
- **13g Public demo** — `lab.xmunoz.dev` shows an animated walkthrough of one request (login,
  token exchange, guardrail, tool call, answer) with the fake users, generated from Git as the
  landing page is; no prompt text, no secret, no login. Like a product tour.
  *Verify:* the page loads signed out; each step names the component that does it; Marta's and
  Ana's paths differ where their roles do.

## Later
Platform layers that enterprise agent platforms (Wonderful, Cohere North) have and the lab lacks.
Channels stay OpenCode + web chat; one tenant (Contoso). Headroom is about 0.6 GB today, under the
1.5 GB target (limits 5.9 GiB + OS ~1.5 GB): 13d makes room before 13e, 14 and 15 add pods.
- **14 Memory** — `memory` MCP server (`remember`, `recall`, `forget_me`) on 13e's Postgres (its
  own database), rows keyed by the token's `sub`, written and read only as the user through
  `/mcp`; entries expire; hosted agents load the user's memories at the start of a chat.
  *Verify:* a preference Marta states is recalled in a new chat from OpenCode and the web chat;
  Ana recalls nothing of Marta's; after `forget_me`, Marta recalls nothing.
- **15 Retrieval** — `contoso-docs` MCP server: fake documents in `tenants/contoso/systems/fake-contoso/docs` with
  allowed roles in front matter, indexed from Git by a Job, embeddings through a new gateway alias
  `embed`, pgvector in 13e's Postgres (its own database). Search filters by the caller's roles
  before ranking; answers cite the document.
  *Verify:* Marta's search finds a manager-only policy; Ana's same query does not; the answer
  names its source.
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
