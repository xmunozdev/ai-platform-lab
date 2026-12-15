# Phases

Phase = milestone, task = issue. Status lives in GitHub; this file is scope and order.

## Done
- **0 Foundations** — WSL2, repo, issues, architecture in my own words.
- **1 Cluster** — k3s, namespaces, quotas, Pod Security, default-deny.
- **2 Model gateway** — agentgateway, aliases `coder`/`fast`/`judge`, failover, laptop tunnel.
- **3 Observability** — OTel collector → Grafana Cloud, gateway traces + metrics, metadata only.
- **4 Tools and fake knowledge** — fake Contoso data, Rovo MCP behind `/mcp`, read-only
  allowlist, tenant binding, `jira-scout` + golden set.
- **6 MCP gateway** (ADR 0025) — role `manager` + token exchange in realm `contoso`;
  `contoso-hr` MCP server (own image, validates its token, filters by subject); federated behind
  `/mcp` with per-target exchange; CEL rules by role; the web chat's hosted agent calls `/mcp` as the user; web
  research as `/mcp` tools (`web_search` + `web_fetch`, SearXNG in `tools`) with a `web-research`
  skill in `contoso-assistant`.

## In progress
- **3b Remote access** — Keycloak, public-gateway + Let's Encrypt, Open WebUI,
  contoso login at `code.lab`, `lab` harness. Model API + `/mcp` at `api.lab` (JWT) and the
  Keycloak console at `auth.lab/admin` (TOTP, lockout), no tunnel (ADR 0033). Left: verify on 5G
  (owner).
  *Verify:* on 5G, MFA login at `code.lab`, a web-search answer with sources, "run `ls`" runs
  nothing, the call shows in Grafana.
- **4b GitOps with Flux** — Flux applies everything from `main`, verify agent posts `vm-smoke`,
  SSH push removed. Left: install verify agent + token (owner), remove old deploy key (owner).
  *Verify:* a merge reaches the VM without SSH from Actions; manual change reverted; bad commit
  → red `vm-smoke` + `fix:` issue.
- **5 Identity** — realm `contoso` (Ana/Luis/Marta), `lab login` + token proxy, gateway
  validates JWTs. Both touchpoints act as the user (ADR 0031): the web chat signs in to
  `contoso` directly and calls models as the user; one daily model budget per user. A contoso
  `platform-admin` with every role, Open WebUI admin and no budget.
  *Verify:* no token → 401; Marta's token → 200; expired → 401; Marta's web chat turn traces
  her `sub`; past her budget, OpenCode and the web chat both get 429.

## Next
- **7 Catalog** (ADR 0027) — catalog as code: one `catalog/mcp/<server>.yaml` per MCP server
  (owner, tier, data class, auth, tools with roles) generates the gateway's targets, role rules,
  tenant binding, token exchange and agent tool lists; inventory table in `catalog/README.md`;
  agents and skills carry owner and tier, an agent's data class derived from its tools;
  `lab setup` links agents and skills into OpenCode. Hosted `contoso-assistant`: one server-side
  agent (prompt, skills, tools from the catalog) that OpenCode and the web chat call by name as
  model `contoso-assistant`, acting as the user through two-hop OBO. agentregistry not adopted for now (no
  gateway config, no authz); the browse UI is phase 10.
  *Verify:* a tool added in one catalog file is listed for its role and denied to others.
- **8 Autonomous agent** — kagent 0.10.x (minimal, bundled Postgres; 1.x needs k8s 1.37 + Substrate),
  `jira-digest` agent with its own Keycloak client and role (two Jira tools), token proxy in
  `agents`, budget enforced at the gateway per agent `sub` plus a runtime step cap. Nightly
  schedule and posting the digest stay an idea.
  *Verify:* the agent answers in-cluster; traces show its identity; past its budget → 429.
- **9 Evals and governance** — calibrated judge; a contoso-hr golden set run as an employee and as
  hr (roles decide what the assistant reveals); a public eval endpoint `auth.lab/eval` for two CI
  identities only (client credentials, own budget); an eval gate in CI on PRs that can change
  answers; AI Act fields per agent (purpose, risk, oversight, a review date that expires).
  *Verify:* a bad prompt change fails CI.
- **10 Hub portal** (ADR 0029) — owner-only admin site at `hub.lab` (oauth2-proxy, realm
  `lab-admin`): agents, MCP servers and tools, costs per agent/user/model (Grafana Cloud, price
  table in Git), the portal's PRs with checks and changed files; forms open `portal/` PRs through
  a GitHub App, automerged when green. No Kubernetes write. A public home at `lab.xmunoz.dev`
  lists every site and who can open it, generated from Git. Next: a sidebar layout with dark
  mode; agent and MCP server files from `main` explained line by line (CRD and catalog field
  docs); users with roles; models (aliases, failover, quotas, prices); status (Flux, `vm-smoke`,
  Edge check); recent activity from the audit records.
  *Verify:* changing an agent's budget in the portal opens a PR, it merges, Flux applies it and the
  portal shows the new budget; a non-owner gets no page.
- **11 Coding agent** — hosted agents share one runtime (an agent is a catalog entry; each gets its
  own Keycloak client, realm `contoso` reconciled from Git); `contoso-coder` for role `developer`
  with web research and GitHub as the user: a GitHub App's user token, stored by Keycloak when the
  user links GitHub, fetched only by the coder's client; it opens PRs from `coder/` branches and
  never merges. agentgateway 1.8.x first.
  *Verify:* on `code.lab`, Marta asks contoso-coder to fix a file → a `coder/` PR under her GitHub
  name; a merge request is refused; contoso-assistant gets no GitHub tools.

## Later
Platform layers that enterprise agent platforms (Wonderful, Cohere North) have and the lab lacks.
Channels stay OpenCode + web chat; one tenant (Contoso). Limits already leave < 1.5 GB headroom:
make room before 14 and 15 add pods.
- **12 Audit trail** (ADR 0036) — every model and `/mcp` call becomes one record: user `sub`,
  agent `azp`, model or tool, allow/deny, status, time; never prompts, arguments or results.
  Gateway access logs → OTel collector → Grafana Cloud logs (free-tier retention, ~14 days), a
  dashboard in Git "what did agent X do as user Y". No new pod.
  *Verify:* Marta's contoso-coder `web_search` shows one allow record with her `sub` and azp
  `contoso-coder`; Ana's refused call shows a deny; no record holds prompt text.
- **13 Guardrails** — agentgateway prompt guards on the model backends (1.8: regex built-ins and
  a webhook, request and response): personal data (card, email, phone) masked or rejected both
  ways; a small injection-guard webhook flags instructions hidden in tool results (web pages,
  documents) before they reach the model. Guards are policy in Git, per model alias.
  *Verify:* a fake card number in a prompt never reaches the model; a fetched page that says
  "ignore your instructions" is flagged and the agent makes no further tool call; a normal turn
  passes.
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
  agent by the user's roles and intent, passing the conversation; tools marked
  `approval: required` in the catalog park the call until a different person with the right role
  approves; the agent tells the user it is waiting.
  *Verify:* Marta's coding request reaches contoso-coder, Ana's does not; Ana's parked action runs
  only after her manager approves; Ana cannot approve her own.
