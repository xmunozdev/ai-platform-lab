# hub-portal

Owner-only admin site for the hub at `hub.lab.xmunoz.dev` (ADR 0029; like an internal developer
portal or Azure AI Foundry's views over Git-managed config). It changes nothing itself: its forms open PRs.
Own namespace `portal`, apart from platform and agents. Deps: `public-gateway`, `kagent-crds`.

- One pod: oauth2-proxy v7.15.6 (realm `lab-admin`, client `hub-portal`, PKCE S256, host-only
  `__Host-` cookie) on 4180, the app on 127.0.0.1:8000 behind it. The app trusts
  `X-Forwarded-Email` because nothing else reaches that port; Bearer tokens are never a session.
- App: Python 3.13, Starlette + Jinja2, Pico.css 2.1.1 and highlight.js 11.11.1 fetched at build by
  checksum, plus `app/static/app.css` (indigo accent, dark sidebar with line icons, cards, stats, badges, light/dark toggle), `app.js` and
  `app/static/favicon.svg` (the tab icon).
  Pages: `/` agents (first the catalog's hosted agents: live state from their Deployment, where to use them, Contoso chat and OpenCode's
  `lab/<agent>`, required role, model alias, linked account, skills, tool-call cap and tools; then kagent
  Agents and ModelConfigs; for each, catalog tools and inventory fields: purpose,
  owner, tier, risk, oversight, reviewed; identity, the gateway's agent budget), `/users` realm
  contoso's people with their groups and machine identities with their realm roles (username, groups and roles only, from the
  realm file on main) and the users' daily model token budget (default and per-user overrides),
  `/skills` each catalog skill (description, owner, tier, tools, the agents that list it; `/skills/<name>/source` shows its `SKILL.md` like the agents' files),
  `/models` each model alias's failover chain (provider, model, eviction, the file's notes) and
  price from `models.yaml` on main, `/mcp` catalog servers and tools by role, `/costs` tokens and cost per caller and model
  alias over 1 and 7 days, `/prs` open and recently merged (14 days) `portal/` PRs with checks
  `check`, `e2e`, `guard`, `/prs/<n>` one of them with its changed files and diff, and `/status`
  every Flux Kustomization and HelmRelease in `flux-system` (Ready, Flux's message, applied
  revision; not Ready first) with main's latest `vm-smoke` status and the last Edge check run that
  wasn't skipped, each linked, and `/activity` the last 100 gateway calls of the audit records
  (ADR 0036, last 14 days: time, agent, user `sub`, tool or model alias, allow/deny), filtered by
  agent, `sub` and decision (exact values, in the server's LogQL query), linked to the Agent
  activity dashboard (`GRAFANA_UI`), and `/workflows/runs` every workflow run of the last 30 days (trigger, requester, approver,
  each step's status and result) from the runner's `GET :8081/runs` (`WORKFLOW_RUNS`; its NetworkPolicy admits only this pod).
- Files, explained (`app/explain.py`): `/agents/<name>/source` (a kagent agent's `manifest`, else
  `tenants/contoso/agents/<name>.yaml`), `/skills/<name>/source` and `/mcp/<target>/source` (its `tenants/contoso/tools/*.yaml`) show the file at
  main's commit, linked on GitHub, each line next to the pinned kagent CRDs' field description
  (`app/field-docs.json`), else its `platform/catalog/schema.yaml` entry, else its comment. Any other name: 404.
  After a kagent-crds bump, regenerate (the tooling self-tests fail while it's stale):
  `scripts/render.sh platform/agent-runtime/kagent-crds vm | python3 platform/experience/hub-portal/app/explain.py --field-docs Agent ModelConfig RemoteMCPServer > /tmp/fd.json && mv /tmp/fd.json platform/experience/hub-portal/app/field-docs.json`
- Forms (`app/changes.py`): the agents' daily token budget (`/`, the `# agents` bucket line of
  `platform/ai-gateway/agentgateway/manifests/agent-budget.yaml`), the users' (`/users`: the `# users` default
  line, and one condition block per override on a realm-contoso user's username, added above the
  `# Users` comment or removed) and a platform role on a catalog tool
  (`/mcp`: the role's `tools` in `tenants/contoso/roles.yaml` plus every output of `platform/catalog/mcp.py`, which is in the image
  and validates as in CI). Each reads main through the Git data API and opens one commit on main's
  head as a PR from `portal/<form>-<time>-<rand>`; invalid input gets a 400 and no PR.
  Creating something is a "New …" button in the page header that opens its own page (`/agents/new`, `/skills/new`);
  changing an existing value is a compact inline form next to it. Both end in "Open a PR".
  The skill form (`/skills/new`, posting to `/skills`): name, description, instructions, an owner already in the catalog and catalog tools become `tenants/contoso/agents/skills/<name>/SKILL.md`,
  its inventory line and every output of `platform/catalog/mcp.py`; a `---` line in the instructions, an unknown tool or owner, or an existing name is refused.
  The workflow form (`/workflows/new`, posting to `/workflows`): name, description, a trigger (chat with a platform role of `tenants/contoso/roles.yaml`, or a cron on a timer) and up to 8 ordered
  steps (tool with `name=value` arguments, agent with its question, approval with its role and text) become `tenants/contoso/workflows/<name>.yaml`, the role's `workflows` line and every
  output of `platform/catalog/hosted.py`; it grants no tool: one whose catalog roles don't name the timer's runner (or, after an approval, the approver) is refused. A chat workflow's PR waits for
  `human-approved` (it changes `tenants/contoso/roles.yaml`); a timer's only when the realm changes (its tools need a scope the runner lacks). Conditions (`if`) and editing a workflow are not in the form.
  The role form (`/roles/new` from Users, posting to `/roles`): a name, realm groups, catalog tools, hosted agents and workflows become
  one block of `tenants/contoso/roles.yaml`, its groups in the `groups` of the agents picked and every output of `platform/catalog/mcp.py` and `platform/catalog/hosted.py`; an unknown group, tool, agent or
  workflow, or an existing name, is refused; the PR waits for `human-approved`. Group membership stays Keycloak's. `/users` lists each person's groups and the platform roles they map to.
  The skill form changes no guarded path, so its PR automerges; no agent lists the skill until the agent form or a change does.
  The agent builder (`/agents/new`): name, purpose, model alias, platform role, skills, tools, sub-agents and tool-call
  cap become `tenants/contoso/agents/<name>.yaml` (`groups`: the role's), then every output of `platform/catalog/mcp.py` and
  `platform/catalog/hosted.py` (Deployment, gateway model, Keycloak client), with their validation: an unknown part, or
  a tool the role can never carry, is refused before any PR. Tools on a linked-account server (GitHub) give the agent
  that `linkedAccount`; tools of two different ones are refused. The realm changes, so the PR waits for `human-approved`. A post whose
  `Origin` isn't the portal's gets a 403 (the cookie is SameSite=Lax).
- PRs: GitHub App `lab-hub-portal-xmunoz` (this repo only). The app signs a 10 min RS256 JWT with the key
  and trades it for installation tokens scoped per use: read pull requests and checks for the
  PR pages, read contents for `/users`, `/models` and the explained files, read commit statuses and actions
  for `/status`, write contents and pull requests for the forms (1 h, renewed before expiry); key, JWT and
  tokens stay on the server. The portal user is the PR body's `Portal-User: <email>` line.
  Automerge merges a green portal PR like a `claude/` one; guarded paths wait for `human-approved`.
- The write token can't update `main`: the repo's ruleset `main` takes changes only through a PR with green `check`, `e2e` and
  `guard`, and allows no force push or deletion (only the owner can bypass it, on a PR). Other branches: the portal's code only
  creates new `refs/heads/portal/*` refs (`open_pr` refuses any other), never updates a ref, never
  merges; plus the pod's isolation (oauth2-proxy in front, edge-only ingress, token on the server).
- Costs: `sum by (caller, alias, gen_ai_token_type) (increase(agentgateway_gen_ai_client_token_usage_sum[1d|7d]))`
  on Grafana Cloud's Prometheus API, from the server only (the token never reaches the browser).
  `caller` and `alias` are the gateway's labels (`platform/ai-gateway/agentgateway`, ADR 0014): `agent-<name>`,
  a user's pseudonymous `sub` or `unknown` (listener chat); `platform/<alias>`. Prices:
  `manifests/prices.json` (USD per 1M input/output tokens per alias); an alias missing there shows
  "no price", never 0.
- Activity: `{service_name="lab-gateway"} | agent="…" | sub="…" | decision="…"` on Grafana Cloud
  Logs' `query_range` (limit 100, backward), from the server only, like the costs query.
- Catalog: `manifests/catalog.json`, written by `platform/catalog/mcp.py` (never by hand); a change rolls
  the pod.
- RBAC: get/list Agents, ModelConfigs and Deployments in `agents`, get `lab-gateway-agent-budget` in
  `platform`, get/list Flux Kustomizations and HelmReleases in `flux-system` (no Secrets). Nothing
  else, no writes.
- Network: ingress only from the public-gateway proxy; egress Keycloak, the API server (6443) and
  public :443 (Grafana Cloud, GitHub). No Kubernetes write.
- e2e: a stand-in Agent + ModelConfig (no kagent controller), fake Secrets (the App key is made
  by `install.sh`), Prometheus and GitHub API stand-ins with fixed answers (`e2e/api-mock.yaml`;
  GitHub's main is this checkout's files, `e2e/repo-fixtures.py`, and it logs the writes it gets);
  app logic is unit tested in `scripts/check.sh` and the image build, the smoke proves login, pages, forms and boundaries.

## Image

`ghcr.io/xmunozdev/hub-portal:<tag>[@<digest>]`, pinned in `manifests/hub-portal.yaml`. Workflow
`hub-portal-image` pushes the tag from `main` (never overwrites one). Changing `app/`: bump the
tag and drop the digest (CI fails a PR that changes `app/` code without it); after pushing the new tag the
workflow opens the PR that pins the digest (`claude/pin-hub-portal-<tag>`, Secret `PIN_TOKEN` in the repo's Actions
secrets: a fine-grained token with Contents and Pull requests write, since a `GITHUB_TOKEN` PR starts no CI). Without it
the job warns and the digest is pinned by hand from its summary.

## Gotchas

- The pod has 0.3 CPU: code a form runs reads YAML with `mcp.read_yaml` (libyaml), never `yaml.safe_load`, about ten times slower.
- The form parser drops blank fields, so a smoke post needs a value in every step column.
- A form opens its PR through several GitHub calls: oauth2-proxy needs `--upstream-timeout=120s`, its 30 s default cuts the post.
- `app/test_server.py` runs inside the image build, which has only `app/` and `platform/catalog/{mcp,hosted,workflows,chat_prompt}.py`: keep its
  fixtures inline, never read other repo files.
- A new file `platform/catalog/mcp.py` writes into `platform/ai-gateway/mcp-gateway/manifests/` must join that test's
  fixture list, or the image build (and e2e) fails.
- That test also asserts `platform/catalog/mcp.py`'s refusal messages: `check.sh` runs it on the repo's
  tree, only the image build proves the files it needs are in the image.
- A generator that starts reading a new folder needs it in `changes.CATALOG_GLOBS` or `HOSTED_GLOBS`, or the forms refuse valid input.
- The forms edit exact lines: the budget's `{key: jwt.sub, tokens: …, burst: …, unit: Hours}  # agents`
  (`# users`, `# user <name>` and its block as `changes.user_block` writes it) and a
  role's one-line `tools: […]` in `tenants/contoso/roles.yaml`, an agent file's one-line `groups: […]`. Reformat those and the form refuses (it says which).
- A change to `platform/catalog/mcp.py`, `hosted.py`, `workflows.py` or `chat_prompt.py` reaches the forms only with a new image tag.

- Costs read `agentgateway_gen_ai_client_token_usage_sum` as Grafana Cloud names it after OTLP; e2e
  uses a stand-in. After a gateway or collector upgrade, run the README query in Grafana Explore once.
- The root FS is read-only: anything that writes a file (the forms' temporary checkout) needs the `/tmp`
  emptyDir, else Python's tempfile raises FileNotFoundError ("GitHub request failed").
- A redirect from the Grafana or GitHub API is an error (urllib would resend the credentials).
- The GHCR package must be public (no pull Secret), else `ImagePullBackOff` and Kustomization
  `hub-portal` not Ready.
- The VM's realm `lab-admin` was imported before client `hub-portal`: create it in the console too.

**Secret** (owner, ns `portal`): `hub-portal-oauth`, keys `client-secret` (= `identity/keycloak-hub-portal`),
`cookie-secret` (32 bytes). After rotation: restart the Deployment.
`hub-portal-grafana` (optional; without it `/costs` says so), keys `url` (the stack's Prometheus
query endpoint, ending `/api/prom`), `username` (its instance ID), `password` (a Cloud access
policy token `glc_…` with scopes `metrics:read` and `logs:read`; a stack service-account token
`glsa_…` gets "invalid token"), `logs_url` (the stack's Loki URL, `https://logs-prod-….grafana.net`)
and `logs_username` (its Loki user; without the logs keys `/activity` names the missing ones). Read
per request: no restart.
`hub-portal-github` (optional; without it `/prs` says so), keys `app-id`, `installation-id`,
`private-key` (the App's PEM). The forms need the App's Contents and Pull requests permissions at
write (else GitHub answers 422 and the form says "GitHub request failed"); `/status` needs Commit
statuses and Actions at read. Rotate: new key on the App page, replace the Secret, delete the old key.

Docs: https://oauth2-proxy.github.io/oauth2-proxy/configuration/providers/keycloak_oidc (7.15) ·
https://www.starlette.io/ · https://picocss.com/docs/classless
- The forms' response streams its steps, so its status is 200 even when the change is refused: read the body (`id="opened"` or `id="refused"`).
- Each streamed step is `<li class="running">` and the CSS spins the one no step follows: never style the
  running step with `:last-child`, which browsers match only once the list's closing tag arrives (the end).
