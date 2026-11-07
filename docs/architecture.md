# Architecture — AI Platform Lab

> Living document. Update it whenever a phase changes the architecture.
> Last updated: 2026-11-07 (autonomous workflow, SSH deploy, throwaway-k3s testing: ADRs 0007–0009).

## 1. Purpose
Build a miniature enterprise AI platform to learn each layer hands-on:
model gateway, identity and OBO, MCP gateway, catalog, agent runtimes, observability, governance.
Constraints: **€0 cost**, **fake data only**, a **4 vCPU / 8 GB** VM, a modest Windows laptop.

## 2. Overview

```
 LAPTOP (Windows + WSL2)            VM (Linux, k3s)                         SaaS (free)
 ┌──────────────────────┐   SSH    ┌──────────────────────────────────┐    ┌────────────────────┐
 │ OpenCode             │  tunnel  │ agentgateway                     │───▶│ Free model APIs    │
 │  - coder agent       │─────────▶│  - LLM routing + failover        │    │ (Gemini, Groq, …)  │
 │  - jira-scout agent  │          │  - MCP federation + CEL authz    │    └────────────────────┘
 │ Claude Code (builds  │          │  - JWT validation, token exchange│───▶┌────────────────────┐
 │  this lab)           │          │ Keycloak (identity, roles, STS)  │    │ Atlassian Free     │
 │ Repo (~/projects)    │          │ agentregistry (catalog)          │    │ (fake Jira/Conf.)  │
 └──────────────────────┘          │ contoso-hr MCP server (ours)     │    └────────────────────┘
                                   │ OTel collector ──────────────────┼───▶ Grafana Cloud
                                   │ kagent (later: unattended agents)│    GitHub (code, board)
                                   └──────────────────────────────────┘
```

## 3. Components

| Component | Role | Where | Phase |
|---|---|---|---|
| WSL2 (Ubuntu) | Same Linux toolchain as the VM | Laptop | 0 |
| Claude Code | Builds the lab from `ready` issues (ADR 0007) | Cloud sessions / laptop | 0 |
| GitHub | Code, issues, Projects board, PRs | SaaS | 0 |
| GitHub Actions | CI: static checks + e2e on throwaway k3s (ADR 0009); deploy over SSH (ADR 0008) | SaaS | 1 |
| k3s | Single-node Kubernetes | VM | 1 |
| agentgateway | One front door: LLM + MCP + A2A, failover, authz, token exchange | VM | 2, 5, 6 |
| Free model APIs | Zero-cost inference (Gemini, Groq, Cerebras, OpenRouter…) | SaaS | 2 |
| OpenCode | Interactive agent runtime (coding + info agents) | Laptop | 2, 4 |
| OTel collector | Receives traces/metrics, fans out to backends | VM | 3 |
| Grafana Cloud (free) | Trace/metrics backend | SaaS | 3 |
| Atlassian Free | Fake Jira + Confluence ("Contoso Iberia") + Rovo MCP | SaaS | 4 |
| Keycloak | Identity provider: users, roles, RFC 8693 token exchange | VM | 5 |
| contoso-hr MCP | Our own MCP server to test OBO + data-level rules | VM | 6 |
| agentregistry | Catalog of MCP servers, skills, prompts, agents | VM | 7 |
| kagent | Runtime for unattended agents with own identity | VM | 8 |
| Evals | Golden sets + LLM judge + CI gate | Repo/CI | 9 |

## 4. Lab → enterprise mapping

| Lab | Enterprise equivalent | Learning-plan lesson |
|---|---|---|
| agentgateway (LLM side) | AI gateway (e.g., Azure APIM AI Gateway) | L1 AI gateway |
| Model aliases + failover | Published model aliases, routing, quotas | L1 |
| Atlassian MCP / RAG later | Data & knowledge layer | L2 |
| OpenCode | Interactive agent runtime (user-delegated) | L3 |
| kagent | Hosted runtime for autonomous agents (e.g., Foundry hosted agents) | L3 |
| OTel collector + Grafana | LLMOps observability (OTel GenAI conventions) | L4 |
| Evals + judge + CI gate | Release gates, continuous evaluation | L4 |
| Keycloak | Entra ID (OBO, app registrations, roles) | Phase 2 security |
| agentgateway (MCP side) + CEL | MCP gateway, PEP; tool visibility + per-call checks | Phase 2 security, deep dive |
| contoso-hr MCP data filtering | Data-level authorization | Phase 2 security |
| agentregistry | Registry / catalog (e.g., Agent 365, API Center) | L5 governance |
| GitHub PRs + branch protection | Change approval, publishing gates | L5 |
| NetworkPolicies | Network isolation, "controls in infrastructure" | Phase 2 low-code |

## 5. Key flows

**A. Interactive coding**
OpenCode (laptop) → SSH tunnel → agentgateway `/v1` → model alias `coder` → priority groups of
free providers; 429 evicts a provider (honoring `Retry-After`) and traffic fails over.

**B. Info agent over fake Atlassian**
`jira-scout` (OpenCode, read-only) → Atlassian Rovo MCP (direct in Phase 4; Atlassian OAuth,
not Keycloak). Answers cite issue keys and page titles.

**C. Governed tool call (Phase 6)**
OpenCode presents a Keycloak JWT → agentgateway validates it → CEL rule decides tool visibility
and per-call access → token exchange (RFC 8693) mints a token for `contoso-hr` → the server
filters records by the user in that token → every hop traced.

**D. Unattended agent (Phase 8)**
kagent agent on a schedule → own service identity → agentgateway (models + tools) → output to
GitHub/Jira → traced.

## 6. Identity and access (target state)
- IdP: **Keycloak** (Entra Free added later as a second IdP to learn Entra OBO specifics).
- Fake users: **Ana** (hr), **Luis** (finance), **Marta** (employee).
- Three authorization levels:
  1. Tool visibility — CEL `mcpAuthorization` rules on `jwt` claims + `mcp.tool.name`.
  2. Per-call check — same rules evaluated on each `call_tool`.
  3. Data-level — `contoso-hr` filters rows by the subject of the exchanged token.
- Atlassian stays outside Keycloak OBO (own OAuth) → illustrates the "token broker" problem.

## 7. Resource budget (VM, 8 GB) — estimates, measure with `kubectl top`

| Component | Approx. RAM |
|---|---|
| OS + k3s | 1–1.5 GB |
| agentgateway | 0.1–0.3 GB |
| Keycloak (+ Postgres) | 0.8–1.2 GB |
| agentregistry (+ shared Postgres) | 0.3–0.6 GB |
| OTel collector | 0.1–0.2 GB |
| contoso-hr MCP | 0.1 GB |
| kagent (Phase 8) | 0.5–1 GB |
| Headroom | ≥ 1.5 GB |

Rules: limits on every pod; one shared Postgres where possible; kagent only from Phase 8.

## 8. Data policy
- **Fake data only** ("Contoso Iberia": HR policies, IT runbooks, Finance space, VPN tickets,
  mixed Spanish/English). Free model tiers may use prompts to improve products.
- Secrets: `.env` locally (gitignored), Kubernetes Secrets on the VM. Never in Git.

## 9. Versions (fill in as we pin them)

| Component | Version | Pinned in phase |
|---|---|---|
| k3s | v1.36.5+k3s1 (planned; kubectl matched) | 1 |
| agentgateway | TBD | 2 |
| OpenCode | 1.19.5 | 0 |
| OTel collector | TBD | 3 |
| Keycloak | TBD (≥ 26.2 for standard token exchange) | 5 |
| agentregistry | TBD | 7 |
| kagent | TBD | 8 |

### Laptop toolchain (WSL2, Ubuntu 26.04)

`.wslconfig`: `memory=6GB`, `processors=6`, `swap=2GB`; `/etc/wsl.conf`: `appendWindowsPath=false`.

| Tool | Version | How installed / pinned |
|---|---|---|
| git | 2.53.0 | Ubuntu apt (security patches) |
| nvm | v0.40.8 | install script, tag-pinned |
| Node | v26.13.0 (LTS) | `nvm alias default` |
| opencode | 1.19.5 | `npm i -g opencode-ai@1.19.5` |
| gh | 2.103.3 | Ubuntu apt (client, not pinned) |
| kubectl | v1.36.6 | pkgs.k8s.io `v1.36` repo + `apt-mark hold` |
| helm | v4.3.1 | binary, sha256 verified |
| claude | 2.1.316 | auto-updates |

### Test tooling (cloud sessions and CI, `scripts/install-tools.sh`, SHA-256 pinned)

| Tool | Version |
|---|---|
| kubectl | v1.36.6 |
| helm | v4.3.1 |
| k3d | v5.8.3 (runs `rancher/k3s:v1.36.5-k3s1`) |

## 10. Open questions
- Does the Atlassian Rovo MCP server work on the Free plan for our site? (Sources disagree — verify in Phase 4.)
- Do Atlassian Free plans support space-level restrictions for permission tests?
- Which agentgateway features used here are open source vs Enterprise (e.g., gateway-issued OBO with `act` claim)?
- Does OpenCode emit useful OTel traces itself, or do we rely on gateway traces?
- Best way to sync catalog → OpenCode config (`arctl configure` doesn't list OpenCode).
- Keycloak RAM footprint on the VM: acceptable, or run it in dev mode with an embedded DB?
- **Control-plane API + UI** (after Phase 9): self-service API/UI to create and manage hub
  elements (agents, tools, aliases, policies). Not yet a phase — scope it when Phase 9 closes.

## 11. Decisions
See `docs/adr/`. Current: 0001–0009.
