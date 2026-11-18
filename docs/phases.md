# Phase plan

Each phase = one GitHub milestone. Each task = one issue → one branch → one PR.
Claude builds `ready` issues end to end (ADR 0007): test on a throwaway k3s (ADR 0009) → PR →
merge → deploy over SSH (ADR 0008). Tasks only the owner can do are labelled `human-task`.

`scripts/create-github-issues.sh` creates these milestones and issues for you.

---

## Phase 0 — Foundations
Goal: a working dev environment and a shared understanding of the plan.
- [x] Set up WSL2 (Ubuntu), `.wslconfig` memory cap, tools inside WSL (git, node, gh, kubectl, helm, opencode, claude)
- [x] Create GitHub repo, push this skeleton, run the issues script, create the Projects board
- [x] ~~Review CLAUDE.md with Claude Code; configure `.claude/settings.json` permissions together (deny `.env`, ask for kubectl/helm)~~
  Skipped: permissions are added ad hoc via approval prompts when needed (issue #3).
- [x] Explain the architecture back in my own words in `docs/learning-log.md`

**Verify:** `wsl -l -v` shows VERSION 2; repo is in `~/projects`; board shows all milestones.

## Phase 1 — Cluster (infra)
Goal: k3s on the VM, reachable safely (SSH only, no public API).
- [x] Install k3s (pinned version), disable what we don't need, namespaces: `platform`, `identity`, `tools`, `agents`, `observability`
- [x] Default LimitRange/ResourceQuota per namespace, Pod Security baseline (`infra/k3s`, ADR 0011)
- [x] ~~SSH tunnel + kubeconfig on the laptop (no public ports)~~
  Skipped: `kubectl` runs on the VM over SSH, read-only by default (`KUBECONFIG=/srv/ai-platform-lab/.kube/inspector`) (#7).
- [x] NetworkPolicy baseline (default deny; allow only what's needed) (`infra/k3s`, #8)

**Verify:** `kubectl get nodes` on the VM; a pod without limits gets defaults; a test pod can't reach the internet.
**Lesson link:** "controls in infrastructure, not in workflows".

## Phase 2 — Model gateway (L1) — closed 2026-11-09
Goal: one OpenAI-compatible endpoint with zero-cost failover (ADRs 0012, 0013).
- [x] Sign up for Groq, Gemini, OpenRouter (no card); keys as Kubernetes Secrets in `platform` (#9, human-task)
- [x] Install agentgateway v1.7.0 in Kubernetes mode: controller + Gateway `lab-gateway` in `platform` (#10)
- [x] Model aliases `coder`, `fast`, `judge` as `AgentgatewayModel` virtual models; only the gateway gets egress (#50)
- [x] Failover across providers + health policy (`!has(response.code) || response.code >= 500 || response.code == 429`) (#11; `!has` and a 30 s backend timeout so a hung provider fails over too, #107)
- [x] Loopback-only NodePort for the SSH tunnel; OpenCode config (#51), then re-run the VM bootstrap (#52, human-task)
- [x] OpenCode on the laptop → gateway via tunnel (#12, human-task). Real traffic surfaced two
  provider quirks, both fixed at the gateway: Gemini tool schemas (#65), Groq `reasoning_content` (#67).
  `coder` is the OpenCode model; Groq's free 8K tokens/min is too small for OpenCode's prompt.
- [x] Bootstrap fails closed when ufw can't be enabled (#59, found re-running #52)

**Verify:** OpenCode answers via the gateway; force a 429 (burst of requests on the VM, mock in e2e) and watch failover in logs.

## Phase 3 — Observability (L4) — closed 2026-11-10
Goal: every model call is traced.
- [x] Content-capture policy: metadata only, no prompt/response text, pseudonymous `sub` from Phase 5 (ADR 0014, #15)
- [x] Grafana Cloud free stack (EU) + write-only OTLP token as Secret `grafana-cloud-otlp` (#70, human-task)
- [x] OTel collector in `observability` (upstream chart, pinned), export to Grafana Cloud (#13)
- [x] agentgateway traces to the collector, 100% sampled, metadata only (#14)
- [x] agentgateway Prometheus metrics scraped by the collector, ≤ 1000 series (#71)
- [x] See one OpenCode request's trace and token metrics in Grafana (#72, human-task)

**Verify:** see the trace of one OpenCode request in Grafana with model, tokens, latency.

## Phase 3b — Remote access
Goal: a web search chat on the phone, behind a Keycloak login (ADRs 0016–0018).
- [ ] DNS records on `xmunoz.dev` and the phase's Secrets (#78, human-task)
- [x] Keycloak in `identity`: realm `lab-admin`, owner only, no self-registration, TOTP, admin through the tunnel (#79)
- [x] `public-gateway` on :80/:443, Let's Encrypt via cert-manager, `auth.lab.xmunoz.dev` serves the realm's login only (#80)
- [x] Secret `open-webui` (#87, human-task)
- [x] Open WebUI + SearXNG in `agents`: chat over the aliases + web search, no code execution (#88; replaces #81, ADR 0018)
- [x] oauth2-proxy login (Keycloak, MFA) in front of it at `code.lab.xmunoz.dev` (#82)
- [x] Harness v0: `lab setup`, `lab tunnel`, `lab doctor` (`clients/lab/`, #83)
- [ ] Owner verify on 5G (#84, human-task)

**Verify:** on 5G, log in with MFA at `code.lab.xmunoz.dev`, a question that needs a web search
gets an answer with sources in Open WebUI, "run `ls`" runs nothing, and the model call shows in Grafana.

## Phase 4 — Tools and fake knowledge (L2)
Goal: an info agent over fake Jira/Confluence, its tools behind the gateway (ADR 0019).
- [x] Atlassian Free site, project `ITS`, read-only scoped token as Secret `atlassian-mcp` (#111, human-task)
- [x] "Contoso Iberia" fixtures in Git (`data/fake-contoso/`, #112)
- [x] Loader from the fixtures to Atlassian (`data/fake-contoso/load.py`, #113)
- [x] Load the fake data with a write token that expires after 1 day (#117, human-task)
- [x] Rovo MCP behind `lab-gateway` at `/mcp`, credential injected by the gateway (#114)
- [x] Read-only tool allowlist at the gateway, CEL on the tool name (#115)
- [x] OpenCode uses the gateway's MCP endpoint; `lab setup` links the catalog (#116)
- [x] `catalog/agents/jira-scout.md`: read-only, cites sources, step limit (#18)
- [x] Mini golden set: 10 questions with expected sources + runner (`evals/jira-scout/`, #19)
- [x] ConfigMap `atlassian-site` with the site's `cloudId` (#128, human-task)
- [x] Gateway sets `cloudId` on every Rovo call; VM smoke does one real read (#129, ADR 0020)
- [x] Requests ending with an assistant message work on Gemini (#130)
- [x] Owner verify (#118, human-task)

**Verify:** jira-scout answers "my open VPN tickets" and "how do I request a laptop?" with correct
citations, can't create a ticket, and its tool calls show in Grafana.

## Phase 4b — GitOps with Flux
Goal: the VM pulls `main` with Flux, so CI holds no SSH key or cluster credential, drift is
reverted, and the red `vm-smoke` → `fix:` loop survives. Supersedes ADR 0008, changes ADR 0010.
Before Phase 5, so later components are written Flux-native once (roadmap 2026-11-13).
Decisions in ADR 0021 (spec 2026-11-13): verify agent on the VM posts `vm-smoke`, Flux on k3d
from an OCI artifact, one cluster-admin reconciler. ADR 0022: `vm-smoke` = Flux health, no revert PR.
- [x] Flux controllers in the repo (`platform/flux`, `clusters/vm`), proven on k3d (#136)
- [x] Bootstrap Flux on the VM through the deploy path; owner adds the generated read-only deploy key (#137)
- [x] Flux applies infra/k3s, agentgateway-crds, cert-manager (#138)
- [x] Flux applies agentgateway, observability, rovo-mcp; `cloudId` via `substituteFrom` from `flux-system/lab-settings` (#139, owner step #152)
- [x] Flux applies Keycloak; admin URL set declaratively (#140)
- [x] Flux applies public-gateway, oauth2-proxy, open-webui; deploy.sh applies nothing (#141)
- [x] VM verify agent reports Flux health as `vm-smoke`, `fix:` issue on red (#142)
- [ ] Install the verify agent and its GitHub token (#143, human-task)
- ~~Red `vm-smoke` → revert PR, Automerge merges it (#144)~~ dropped, ADR 0022
- [x] Drift test on k3d (#145)
- [x] Remove the SSH push path (#146)
- [ ] Remove the deploy key + owner verify (#147, human-task)

**Verify:** a merge reaches the VM without SSH from Actions; a manual change is reverted within
the interval; a bad commit gives a red `vm-smoke` and a `fix:` issue.

## Phase 5 — Identity (Lesson 5 / Phase 2 security)
Goal: identity comes from the token.
- [x] Realm `contoso` in the Keycloak from Phase 3b (#20); users Ana/Luis/Marta; roles hr/finance/employee
- [x] OpenCode/clients obtain a Keycloak token (`lab login` + local token proxy, ADR 0017)
- [x] agentgateway validates JWTs (issuer, audience, JWKS)

**Verify:** request without token → 401; with Marta's token → 200; expired token → 401.

## Phase 6 — MCP gateway (deep dive)
Goal: the three authorization levels and OBO, end to end (ADR 0025).
- [ ] Secrets for token exchange; `contoso-hr` image public on GHCR (#182, human-task)
- [ ] Realm `contoso`: role `manager` (Luis), token exchange to audience `contoso-hr` (#26)
- [ ] `contoso-hr` MCP server in `tools`: validates its own token, filters rows by subject (#23)
- [ ] Federate it behind `/mcp` (FailOpen) with per-target token exchange (RFC 8693) (#24)
- [ ] CEL tool rules by role: visibility + per-call (#25)
- [ ] Revocation: remove Ana's role → blocked after token refresh, lag ≤ 5 min (#27)
- [ ] Pseudonymous `sub` on gateway spans (#183)
- [ ] Spike: Open WebUI forwards the user's contoso token to `/mcp`, so jira-scout works on the
  phone (#184; the build issue follows from it)
- [ ] Owner verify (#185, human-task)

**Verify:** Marta can't see `get_salary_bands`; Luis sees only his team; traces show user identity per call.

## Phase 7 — Catalog (L5)
Goal: one catalog for MCP servers, skills, prompts.
- [ ] Install agentregistry (pinned; shared Postgres)
- [ ] Publish `contoso-hr` MCP + 2 skills; metadata: owner, tier, data classification
- [ ] Sync catalog → OpenCode config (`lab sync`, ADR 0017)

**Verify:** add a skill to the registry → it appears in OpenCode after sync, no manual edits.

## Phase 8 — Autonomous agent (L3)
Goal: an agent that runs without me, under its own identity.
- [ ] Install kagent (pinned, minimal profile)
- [ ] Agent: nightly digest of new Jira tickets → GitHub issue comment (read-only on Jira)
- [ ] Own Keycloak client (service identity), least privilege, step/budget limits

**Verify:** it runs with my laptop off; trace shows the agent identity, not mine.

## Phase 9 — Evals and governance (L4/L5)
Goal: changes can't silently make things worse.
- [ ] Golden sets for jira-scout and contoso-hr (incl. permission + injection cases)
- [ ] Calibrated LLM judge (`judge` alias) for groundedness
- [ ] GitHub Action: run evals on PRs touching prompts/agents/gateway config
- [ ] Registry metadata review: every agent has owner, tier, data class (AI Act-style inventory)
- [ ] Optional: Entra ID Free as second IdP (Entra OBO via agentgateway)

**Verify:** a deliberately bad prompt change fails CI.
