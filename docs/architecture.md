# Architecture — AI Platform Lab

> What is deployed now. A PR that changes a component, flow, namespace, network path or pin
> updates the matching diagram and table here (the `reviewer` blocks it otherwise; `check.sh`
> checks components and chart versions are listed). History lives in ADRs and PRs.

## 1. Purpose
A miniature enterprise AI platform to learn each layer hands-on: model gateway, identity and
OBO, MCP gateway, catalog, agent runtimes, observability, governance. Constraints: **€0**,
**fake data only**, a **4 vCPU / 8 GB** VM, a modest Windows laptop.

## 2. Overview

### 2.1 Platform

Solid = live, dashed = planned (phase in brackets). Every lab namespace is default-deny
(DNS to CoreDNS only, #8) with Pod Security `baseline`; each edge below is an allow policy
shipped with its component. Flux applies every component from `main` (ADR 0021).

- **Private:** `lab-gateway`, the model API and the Keycloak admin console. The laptop reaches
  them over an SSH tunnel to loopback-only NodePorts (§5b).
- **Public:** only `public-gateway` (ADR 0016). `auth.lab.xmunoz.dev` serves `/realms/lab-admin`,
  `/realms/contoso` and `/resources`; `code.lab.xmunoz.dev` goes to oauth2-proxy, then Open WebUI.
- **Egress to the internet (public :443):** the `lab-gateway` proxy (the only pod reaching model
  APIs; also Rovo MCP), the OTel collector (Grafana Cloud), SearXNG (the only one in `agents`),
  cert-manager (ACME, plus :80 for its HTTP-01 self-check and the API server), Flux's
  source-controller (also :22; the other Flux controllers reach only its artifact port and the
  API server). Keycloak's only egress is its Postgres; `public-gateway`'s is Keycloak,
  oauth2-proxy, solver pods and xDS.
- **In-cluster callers** carry the label the target admits: `lab.ai/keycloak-client` (→ Keycloak,
  from `identity`, `platform`, `agents`), `lab.ai/chat-client` (oauth2-proxy → Open WebUI),
  `lab.ai/gateway-client` (→ `lab-gateway` `http`, from `platform`), `lab.ai/gateway-chat-client`
  (Open WebUI → `lab-gateway` `chat` :8080), `lab.ai/otel-client` (→ collector). Keycloak also
  admits the node (tunnel NodePort 30081).

```mermaid
flowchart LR
  subgraph laptop["Laptop · WSL2"]
    oc["OpenCode<br/>aliases coder · fast · judge<br/>jira-scout (read-only, lab-tools)"]
    lab["lab harness<br/>setup · tunnel · doctor<br/>login · proxy :8089 · sync [P7]"]
  end
  subgraph phone["Phone · 5G"]
    ph["Browser"]
  end

  subgraph vm["VM · k3s · every lab namespace default-deny, DNS only, plus explicit allows"]
    subgraph ns_platform["ns: platform · quota 1.5Gi"]
      gwc["agentgateway controller<br/>Gateway API · xDS"]
      gw["agentgateway proxy · lab-gateway<br/>aliases coder · fast · judge<br/>/mcp → Rovo MCP<br/>http :80: contoso JWT · chat :8080: key<br/>CEL authz · token exchange [P5,6]"]
      pgw["agentgateway proxy · public-gateway<br/>LoadBalancer :443 TLS Let's Encrypt<br/>:80 ACME + 301 to https"]
      reg["agentregistry<br/>catalog [P7]"]
      pg[("Postgres<br/>shared [P5,7]")]
    end
    subgraph ns_identity["ns: identity · quota 1.5Gi"]
      kc["Keycloak 26.8 · issuer auth.lab.xmunoz.dev<br/>realm lab-admin (TOTP) · realm contoso<br/>(fake users, lab-cli) · STS [P5]"]
      kcpg[("Postgres 18<br/>Keycloak only · 1Gi PVC")]
    end
    subgraph ns_tools["ns: tools · quota 512Mi"]
      hr["contoso-hr MCP<br/>row-level filtering [P6]"]
    end
    subgraph ns_agents["ns: agents · quota 1.5Gi"]
      ka["kagent<br/>unattended agents [P8]"]
      o2p["oauth2-proxy 7.15 · login for code.lab<br/>OIDC code flow + PKCE · TOTP via Keycloak"]
      owui["Open WebUI · hosted chat<br/>aliases only · no code execution<br/>history on 1Gi PVC"]
      sx["SearXNG<br/>keyless metasearch"]
    end
    subgraph ns_smoke["ns: lab-smoke · quota 256Mi · PSA privileged, hostNetwork-only VAP"]
      probes["smoke probes<br/>k3d only (ADR 0022)"]
    end
    verifyag["lab-verify · systemd timer (#142)<br/>Flux Ready → vm-smoke"]
    subgraph ns_obs["ns: observability · quota 512Mi"]
      otel["OTel collector<br/>OTLP :4317 · :4318<br/>traces · metrics"]
    end
    subgraph ns_cm["ns: cert-manager · quota 768Mi"]
      cm["cert-manager v1.21<br/>controller · webhook · cainjector"]
    end
    subgraph ns_flux["ns: flux-system · quota 1.5Gi"]
      flux["Flux v2.10<br/>source · kustomize · helm controllers<br/>applies clusters/vm"]
    end
  end

  subgraph saas["SaaS (free tiers)"]
    llm["Model APIs<br/>Groq · Gemini · OpenRouter :free"]
    atl["Atlassian Free<br/>fake Jira/Confluence · Rovo MCP"]
    graf["Grafana Cloud<br/>traces · metrics"]
    gh["GitHub<br/>repo · issues · Actions"]
    exa["Exa search<br/>mcp.exa.ai"]
    le["Let's Encrypt<br/>ACME"]
    web["Search engines<br/>public :443"]
    charts["Chart registries (OCI)<br/>quay.io · cr.agentgateway.dev · ghcr.io"]
  end

  gwc -- "xDS :9978" --> gw
  gwc -- "xDS :9978" --> pgw
  ph -- "HTTPS auth.lab · code.lab" --> pgw
  pgw -- "auth.lab: /realms/lab-admin · /realms/contoso · /resources only" --> kc
  pgw -- "code.lab: all paths :4180" --> o2p
  cm -- "ACME orders · egress: public :443" --> le
  le -- "HTTP-01 :80 → solver route" --> pgw
  o2p -- "token · JWKS in-cluster :8080<br/>(keycloak-client)" --> kc
  o2p -- "logged-in only · X-Forwarded-Email<br/>(chat-client) :8080" --> owui
  owui -- "aliases · chat :8080 + static key<br/>(gateway-chat-client)" --> gw
  owui -- "search JSON :8080" --> sx
  sx -- "egress: public :443 only" --> web
  oc -. "websearch (OPENCODE_ENABLE_EXA)" .-> exa
  lab -- "config · catalog links · SSH tunnel · doctor" --> oc
  oc -- "lab proxy :8089 adds Bearer (contoso)<br/>SSH tunnel → 127.0.0.1:30080<br/>/v1 aliases · /mcp lab-tools" --> gw
  lab -- "lab login: auth code + PKCE · refresh<br/>(lab-cli, via public-gateway)" --> pgw
  lab -- "SSH tunnel → 127.0.0.1:30081 · admin console" --> kc
  gw -- "MCP /mcp · read-only service token<br/>6 read tools allowlisted (CEL)<br/>egress: public :443 only" --> atl
  gw -- "aliases → failover chains<br/>egress: public :443 only" --> llm
  gw -. "exchanged token [P6]" .-> hr
  gwc -- "JWKS contoso :8080<br/>(keycloak-client)" --> kc
  gw -. "token exchange [P5]" .-> kc
  ka -- "service identity" --> gw
  ka -- "digest comment" --> gh
  reg --> pg
  kc -- ":5432" --> kcpg
  oc -. "catalog sync [P7]" .-> reg
  gw -- "OTLP gRPC :4317 · traces<br/>metadata only" --> otel
  otel -- "scrape :15020 /metrics · 30 s<br/>≤ 1000 series" --> gw
  hr -- "OTLP" --> otel
  otel -- "OTLP/HTTP · basicauth<br/>egress: public :443 only" --> graf
  flux -- "GitRepository lab · main over SSH :22<br/>read-only deploy key" --> gh
  flux -- "charts · egress: public :443" --> charts
  flux -- "applies every component from main<br/>(Kustomizations · HelmReleases)" --> ns_platform
  verifyag -- "reads Flux objects as lab-smoke<br/>(no Secrets)" --> flux
  verifyag -- "commit status vm-smoke · fix: issue" --> gh

  classDef planned stroke-dasharray: 5 4
  class reg,pg,hr,ka,verifyag planned
```

### 2.2 Delivery: how a change reaches the VM (ADRs 0007, 0009, 0021, 0022)

```mermaid
flowchart TD
  idea["Idea / phase task"] -- "/spec with owner" --> issue["Issue: ready<br/>(or human-task → owner)"]
  issue -- "/implement · /nightly" --> plan["Plan comment<br/>planner agent for M"]
  plan --> build["Config, then outcome checks<br/>(component contract, ADR 0022)"]
  build --> local["check.sh + e2e.sh<br/>throwaway k3s in Docker"]
  local --> rev["reviewer agent"]
  rev -- "blocking findings" --> build
  rev --> pr["PR"]
  pr --> ci["CI: static checks · guard ·<br/>e2e on k3d: install deps + dependents,<br/>smoke changed only (fast checks)"]
  ci -- "red" --> build
  ci --> guarded{"guarded path?<br/>CI · Claude · deploy · Flux wiring<br/>checks · policy exemptions"}
  guarded -- "yes" --> owner["owner adds human-approved"]
  guarded -- "no" --> merge["Automerge (squash)"]
  owner --> merge
  merge -- "≤ 1 min" --> fluxpull["Flux on the VM pulls main, applies<br/>clusters/vm + every component"]
  nightly["Nightly e2e --all on main<br/>(smokes every component, slow checks too)"] -- "red" --> bug["fix: issue<br/>bug · ready · priority:high"]
  bug --> issue
  fluxpull -- "every minute: Ready at the commit?" --> verify["lab-verify timer on the VM:<br/>Flux health only, no smoke"]
  verify -- "vm-smoke success" --> done["Deployed · issue closed"]
  done --> edge["Edge check workflow:<br/>ports · redirects · certificate"]
  verify -- "vm-smoke failure → fix: VM smoke failed<br/>(Flux messages · inspect)" --> bug
```

- **Flux** pulls `main` with a read-only deploy key generated on the VM (`platform/flux/install.sh`)
  and applies `clusters/vm`. e2e proves the same path on k3d: the working tree is pushed to a
  local registry as an OCI artifact. Nothing in GitHub Actions logs in to the VM, and nothing
  rolls back: a revert PR (or HelmRelease remediation) does. On a new or rebuilt VM the owner
  bootstraps Flux once (`deploy/README.md`, #176).
- **CI:** PRs smoke only changed components (Markdown-only changes don't count) and skip the
  slow, wait-based smoke checks; dependencies and dependents are installed, not smoked.
  `E2E nightly` smokes everything on `main` with the slow checks (`SMOKE_FULL=1`) and opens or
  comments on a `fix: e2e --all failed on <sha>` issue (#94).
- **Verify agent** (`deploy/verify.sh`, `lab-verify.timer` every minute, user `labverify`,
  outbound only). On a new commit of GitRepository `lab` it posts `vm-smoke` `pending`, waits up
  to 15 min for every Kustomization and HelmRelease to be Ready at it, fetches Flux's artifact
  (sha256 checked) for its pinned tools, and posts `success`. Otherwise `failure` plus an issue
  `fix: VM smoke failed on <sha7>` with Flux's messages and inspect output (gitleaks-scanned).
  It reads as `lab-smoke` (§6), runs no smoke (ADR 0022), and marks a commit verified only after
  its report is posted. After `success` it keeps that tree as `/srv/ai-platform-lab/current`
  (5 kept), from which the owner re-runs `bootstrap-vm.sh`. Then `Edge check` probes from the
  internet.

**Drift rule** (#145, proven by `platform/flux/smoke.sh`). A hand-made `kubectl` change is
**reverted** within the 10 min interval when Flux set that field (kustomize re-applies; helm
`driftDetection.mode: enabled`); **kept** when Flux never set it, except that kustomize-controller
takes over `kubectl`'s own field managers, so plain `kubectl` additions to a Kustomization's
objects are dropped too; **re-created** when the object is deleted. "Git is the only way in"
holds for what Git says, not for what it leaves out.

## 3. Components

Every VM component is applied by Flux (Kustomization, plus a HelmRelease for charts).

| Component | Role | Where | Phase |
|---|---|---|---|
| WSL2 (Ubuntu) | Same Linux toolchain as the VM | Laptop | 0 |
| Claude Code | Builds the lab from `ready` issues (ADR 0007) | Cloud / laptop | 0 |
| GitHub | Code, issues, board, PRs | SaaS | 0 |
| GitHub Actions | CI: static checks, e2e on throwaway k3s (ADR 0009), nightly `e2e-nightly.yml`; `Edge check` after `vm-smoke` success (internet probes, no credential) | SaaS | 1 |
| k3s | Single node. `infra/k3s`: namespaces, LimitRanges, quotas, Pod Security, default-deny policies (ADR 0011, #8), namespace `lab-smoke` and `lab-smoke` RBAC (#142) | VM | 1 |
| Verify agent | `deploy/verify.sh` on a systemd timer: Flux Ready → `vm-smoke` (§2.2) | VM | 4b |
| agentgateway | Gateway `lab-gateway` in `platform` (controller + proxy). Aliases `coder`, `fast`, `judge` over `Internal` provider models (#50), each a failover chain with health eviction, listener retry (#11) and a 30 s backend timeout (#107); traces to the collector, metadata only (#14), caller's `sub` on listener `http` (#183); metrics on 15020 (#71). Listener `http` requires a realm-`contoso` JWT; listener `chat` (:8080, Open WebUI only) a static key (#22) | VM | 2, 5, 6 |
| agentgateway-crds | Gateway API v1.6.3 (standard, vendored) + agentgateway CRDs | VM | 2 |
| Free model APIs | Groq, Gemini; OpenRouter `:free` last. No card on any account | SaaS | 2 |
| OpenCode | Interactive agent runtime; MCP server `lab-tools` = the gateway's `/mcp`, its tools denied to every agent that doesn't allow them (`build`, `plan` never see the schemas); `jira-scout` read-only over it (#18) | Laptop | 2, 4 |
| lab harness | `clients/lab/lab.py` (stdlib, ADR 0017): `setup` (pinned OpenCode, config from the repo template, catalog links), `tunnel` (8080 → gateway, 8081 → Keycloak admin), `login` (realm `contoso`, client `lab-cli`, PKCE; refresh token in `~/.config/lab`), `proxy` (127.0.0.1:8089 → gateway, valid access token on every call, refreshed on demand), `doctor` (incl. MCP `initialize` on `/mcp`, login state). Convenience, not control | Laptop | 3b, 5, 7 |
| public-gateway | Second Gateway with its own proxy, the only public entry (ADR 0016): LoadBalancer :443 (TLS for `auth.lab`, `code.lab`), :80 ACME + 301; sets `X-Forwarded-*` for Keycloak; egress Keycloak, oauth2-proxy, solver pods, xDS | VM | 3b |
| Flux | `platform/flux` (ADR 0021): source, kustomize, helm controllers in `flux-system` (`flux install --export` + lab patches); root `clusters/vm` (GitRepository `lab`, Kustomizations `flux-system`, `lab-root`); owner values from ConfigMap `flux-system/lab-settings`. The only delivery path: it applies itself and every component | VM | 4b |
| cert-manager | Let's Encrypt for `public-gateway`: HTTP-01 through the Gateway (Squarespace DNS has no API); ClusterIssuers `letsencrypt-staging`/`-prod`; Pebble in e2e | VM | 3b |
| oauth2-proxy | Login for `code.lab` (#82): `keycloak-oidc`, realm `lab-admin`, client `opencode-web`, PKCE S256; cookie `Secure`/`HttpOnly`/`SameSite=Lax`, ≤ 12 h; sets `X-Forwarded-Email`, strips a client's copy; ingress `public-gateway` only. agentgateway v1.7.0 has no browser-login policy in Kubernetes mode | VM | 3b |
| Open WebUI | Hosted chat (ADR 0018): gateway aliases, SearXNG search, no code execution or plugins, 1Gi PVC; trusts only oauth2-proxy's header; admin `owner@lab.xmunoz.dev` | VM | 3b |
| SearXNG | Keyless metasearch for Open WebUI, in `platform/open-webui` | VM | 3b |
| OTel collector | `observability` (#13, ADR 0014): OTLP from labelled pods and the gateway (4317), scrapes the proxy every 30 s with drop rules, exports to Grafana Cloud (Secret `grafana-cloud-otlp`); no logs | VM | 3 |
| Grafana Cloud (free) | Traces and metrics backend | SaaS | 3 |
| rovo-mcp | Rovo MCP at `lab-gateway` `/mcp` (ADR 0019): `AgentgatewayBackend lab-mcp` (`prefixMode: Never`) + HTTPRoute; `Authorization` from Secret `atlassian-mcp` overrides the client's; `rovo-mcp-read-tools` allows six read tools (#115); `rovo-mcp-tenant` sets `cloudId` from `lab-settings` and hides it from schemas (ADR 0020). Config only, no pods | VM | 4 |
| Atlassian Free | Fake Jira + Confluence ("Contoso Iberia", `data/fake-contoso/`, loaded once by the owner with `load.py` and a 1-day write token) + Rovo MCP, reached only through the gateway | SaaS | 4 |
| Keycloak | `platform/keycloak` (#79): issuer `https://auth.lab.xmunoz.dev`, own Postgres, realm `lab-admin` (owner, TOTP, client `opencode-web`); admin console via the tunnel only (NodePort 30081); master's frontend URL set by a Job. Realm `contoso` (#20): fake users Ana/Luis/Marta, roles `hr`/`finance`/`employee`, public client `lab-cli` (PKCE, `aud: lab-gateway`) | VM | 3b, 5 |
| contoso-hr MCP | Our MCP server for OBO + data-level rules | VM | 6 |
| agentregistry | Catalog of MCP servers, skills, prompts, agents | VM | 7 |
| kagent | Runtime for unattended agents with own identity | VM | 8 |
| Evals | Golden sets + LLM judge + CI gate; baseline `evals/jira-scout/` + laptop runner | Repo/CI | 4, 9 |

## 4. Lab → enterprise mapping

| Lab | Enterprise equivalent | Learning-plan lesson |
|---|---|---|
| agentgateway (LLM side) | AI gateway (e.g., Azure APIM AI Gateway) | L1 AI gateway |
| Model aliases + failover | Published model aliases, routing, quotas | L1 |
| Atlassian MCP / RAG later | Data & knowledge layer | L2 |
| OpenCode | Interactive agent runtime (user-delegated) | L3 |
| kagent | Hosted runtime for autonomous agents (e.g., Foundry hosted agents) | L3 |
| public-gateway + oauth2-proxy | Identity-aware public edge (Front Door / App Gateway + Entra login) | Phase 2 security |
| Open WebUI | Hosted chat UI as a thin, untrusted client (Copilot / ChatGPT Enterprise UI) | L3 |
| lab harness | Developer "golden path" CLI (`az login` + managed settings + internal CLI) | L3 / L5 |
| OTel collector + Grafana | LLMOps observability (OTel GenAI conventions) | L4 |
| Evals + judge + CI gate | Release gates, continuous evaluation | L4 |
| Keycloak | Entra ID (OBO, app registrations, roles) | Phase 2 security |
| agentgateway (MCP side) + CEL | MCP gateway, PEP; tool visibility + per-call checks | Phase 2 security, deep dive |
| contoso-hr MCP data filtering | Data-level authorization | Phase 2 security |
| agentregistry | Registry / catalog (e.g., Agent 365, API Center) | L5 governance |
| GitHub PRs + branch protection | Change approval, publishing gates | L5 |
| NetworkPolicies | Network isolation, "controls in infrastructure" | Phase 2 low-code |

## 5. Key flows

### A. Interactive coding with failover

`model=coder` is the chain `gemini-flash` → `gemini-flash-lite` → `openrouter-gemma`; unknown or
concrete model names get 404. v1.7.0 behaviour:
- A 429, 5xx or no answer within the 30 s backend timeout evicts the model for 30 s (longer on
  repeats); the health condition counts a missing response (`!has(response.code)`). Streams are
  never cut once headers arrive.
- The listener retry re-sends to the next priority. With a fixed eviction `duration`,
  `Retry-After` is **ignored** (the docs say otherwise). Bodies over 64 KiB aren't retried.
- Provider quirks fixed per model: Gemini rejects `exclusiveMinimum` in tool schemas (#65, drop
  when `ALLOWED_SCHEMA_FIELDS` is fixed) and a trailing assistant message (re-sent as `user`,
  #130); Groq rejects `reasoning_content` (#67).
- Spans carry the alias (`agw.ai.original_model`), the provider model (`gen_ai.request.model`),
  tokens and latency, never prompt or reply text (ADR 0014).

```mermaid
sequenceDiagram
  autonumber
  participant OC as OpenCode (laptop)
  participant GW as agentgateway
  participant P1 as gemini-flash (priority 0)
  participant P2 as gemini-flash-lite (priority 1)
  participant OT as OTel collector → Grafana
  OC->>GW: POST /v1/chat/completions model=coder (via SSH tunnel)
  GW->>P1: forward
  P1-->>GW: 429 (Retry-After ignored), or no answer within 30 s
  Note over GW: health policy evicts P1 for 30 s, retry after 500 ms (body ≤ 64 KiB)
  GW->>P2: retry on next priority
  P2-->>GW: 200
  GW-->>OC: 200 (alias hides the provider)
  GW-)OT: span: alias, provider model, tokens, latency, attempts, caller's sub
  OT->>GW: scrape /metrics :15020 every 30 s
```

### B. Info agent over fake Atlassian (ADR 0019)

`jira-scout` runs on `coder`, stops after 8 steps and is told about six tools; the gateway
enforces them. Other tools are dropped from `tools/list` and denied on `tools/call`. The laptop
holds no Atlassian credential, and agents never know or choose the site (`cloudId`, ADR 0020).

```mermaid
sequenceDiagram
  autonumber
  participant JS as jira-scout (OpenCode)
  participant GW as agentgateway (lab-gateway)
  participant RV as Atlassian Rovo MCP
  JS->>GW: MCP tools/list · tools/call on /mcp + Marta's contoso JWT (lab proxy)
  GW->>GW: validate JWT (issuer, aud, JWKS) · drop it
  GW->>GW: set cloudId from lab-settings · CEL allowlist of read tools
  GW->>RV: call + Authorization from Secret atlassian-mcp (read scopes)
  RV-->>GW: issues + pages (as the token's account)
  GW-->>JS: result (span: tool name, caller's sub, no arguments)
```

### C. Governed tool call with OBO (Phases 5–6; JWT validation live, the rest planned)

```mermaid
sequenceDiagram
  autonumber
  participant OC as OpenCode as Marta
  participant KC as Keycloak
  participant GW as agentgateway
  participant HR as contoso-hr MCP
  OC->>KC: log in (realm contoso)
  KC-->>OC: JWT (sub=marta, role=employee, aud=gateway)
  OC->>GW: MCP tools/list + JWT
  GW->>GW: validate issuer, audience, JWKS · CEL level 1 hides tools
  GW-->>OC: tools without get_salary_bands
  OC->>GW: tools/call get_my_absences
  GW->>GW: CEL level 2: per-call check
  GW->>KC: token exchange RFC 8693 (audience=contoso-hr)
  KC-->>GW: narrow token for contoso-hr
  GW->>HR: call with exchanged token
  HR-->>GW: Marta's absences only (level 3: rows by subject)
  GW-->>OC: result (span: enduser.pseudo.id = sub)
```

### D. Unattended agent (Phase 8, planned)

A kagent schedule runs the digest agent, which gets a least-privilege token from Keycloak by
client credentials (its own service identity), calls the model and read-only Jira tools through
the gateway with step and budget limits, and posts the digest as a GitHub issue comment. Traces
show the agent's identity, not the owner's.

### E. Phone login to the hosted chat

```mermaid
sequenceDiagram
  autonumber
  participant B as Phone browser
  participant PG as public-gateway (TLS)
  participant O as oauth2-proxy (agents)
  participant KC as Keycloak (realm lab-admin)
  participant W as Open WebUI
  B->>PG: GET https://code.lab.xmunoz.dev/
  PG->>O: all paths of code.lab
  O-->>B: 302 to auth.lab …/auth (PKCE S256) + CSRF cookie
  B->>KC: password + TOTP (via public-gateway, /realms/lab-admin only)
  KC-->>B: 302 to code.lab/oauth2/callback?code=…
  B->>O: GET /oauth2/callback
  O->>KC: redeem code at keycloak.identity.svc:8080 (in-cluster) · verify ID token
  O-->>B: 302 to / + session cookie (code.lab only, ≤ 12 h)
  B->>O: GET /
  O->>W: X-Forwarded-Email from the session (client copies stripped)
  Note over O,W: no session: / → 302 to login, /api/* → 401
```

## 5b. VM access paths (ADRs 0010, 0016)

- **Inbound:** SSH only, plus 80/443 via k3s ServiceLB (which binds before ufw sees traffic, so
  the control is that only `public-gateway` is a LoadBalancer). The Edge check workflow checks
  from the internet: SSH, 80, 443 answer; API, kubelet, NodePorts don't; `http://` redirects;
  `/admin/` is 404; the certificate covers both names.
- **NodePorts** 30080 (gateway) and 30081 (Keycloak admin) bind to loopback only (kube-proxy
  `nodeport-addresses=127.0.0.1/32`, #51). That arg is the boundary: `bootstrap-vm.sh` sets it,
  and `check-nodeports.sh` proves it in e2e.
- **Outbound only for delivery:** Flux pulls `main`; the verify agent posts to the GitHub API.
  GitHub Actions holds no SSH key or cluster credential (ADR 0021).

```mermaid
flowchart LR
  subgraph internet["Internet"]
    gha["GitHub Actions<br/>Edge check (TCP/HTTPS probes)"]
    ghsrc["github.com<br/>repo main (SSH, read-only key)"]
    ghapi["GitHub API<br/>commit statuses · issues"]
    lap["Owner laptop<br/>OpenCode → lab proxy :8089 → localhost:8080"]
    br["Browser · phone<br/>auth.lab · code.lab"]
    le["Let's Encrypt<br/>HTTP-01 validation"]
  end
  subgraph vm["VM (ufw: inbound SSH only; 80/443 via ServiceLB)"]
    sshd["sshd + fail2ban"]
    api["k3s API :6443<br/>(not public)"]
    np["NodePort lab-gateway-nodeport<br/>127.0.0.1:30080 only"]
    gw["agentgateway proxy<br/>lab-gateway :80 contoso JWT (ns platform)"]
    npk["NodePort keycloak-nodeport<br/>127.0.0.1:30081 only"]
    kc["Keycloak :8080 (ns identity)<br/>admin hostname localhost:8081"]
    slb["ServiceLB<br/>host :80 · :443"]
    pgw["agentgateway proxy<br/>public-gateway (ns platform)"]
    o2p["oauth2-proxy :4180<br/>(ns agents)"]
    verify["lab-verify timer<br/>(user labverify, #142)"]
    sc["source-controller<br/>artifact (ns flux-system)"]
  end
  gha -- "probe :22" --> sshd
  gha -- "probes :80 · :443 · cert" --> slb
  sc -- "git pull every 1m" --> ghsrc
  verify -- "lab-smoke (reads, no Secrets)<br/>lab-inspector (view)" --> api
  verify -- "ClusterIP, sha256 checked" --> sc
  verify -- "HTTPS out: fine-grained token<br/>statuses + issues, this repo" --> ghapi
  lap -- "ssh -N -L 8080:127.0.0.1:30080<br/>(owner's SSH login)" --> sshd
  sshd -- "tunnel to loopback" --> np
  np -- "kube-proxy DNAT · policy lab-gateway-nodeport" --> gw
  lap -- "ssh -N -L 8081:127.0.0.1:30081<br/>(admin console)" --> sshd
  sshd -- "tunnel to loopback" --> npk
  npk -- "kube-proxy DNAT · policy keycloak (from 10.42.0.1)" --> kc
  br -- "HTTPS :443 · HTTP :80 → 301" --> slb
  lap -- "HTTPS auth.lab /realms/contoso<br/>(lab login, token refresh)" --> slb
  le -- "HTTP :80 /.well-known/acme-challenge" --> slb
  slb -- "policy public-gateway-proxy" --> pgw
  pgw -- "/realms/lab-admin · /realms/contoso · /resources only<br/>(keycloak-client label)" --> kc
  pgw -- "code.lab · policy oauth2-proxy" --> o2p
```

## 6. Identity and access
- IdP: **Keycloak** (Entra Free later as a second IdP, for Entra OBO specifics).
- Live: realm **`lab-admin`**, the owner only (password + TOTP), for `code.lab` via oauth2-proxy.
  No roles: Open WebUI makes `owner@lab.xmunoz.dev` admin, any other email `pending`.
- Live: realm **`contoso`**, the fake tenant: **Ana** (`hr`, `employee`), **Luis** (`finance`,
  `employee`), **Marta** (`employee`); passwords from Secret `keycloak-contoso-users` at import.
  Public client `lab-cli` (auth code + PKCE S256, loopback redirect): access tokens with
  `aud: lab-gateway`, only the three app roles, 5 min; SSO idle 30 min, max 10 h. No MFA.
- Live: `lab login` + `lab proxy` (ADR 0017) put Marta's (or `--user`'s) access token on every
  OpenCode call; the refresh token is SSO-session bound (no `offline_access`), so the realm's idle
  and max limits apply to the laptop too.
- Live: `lab-gateway`'s `http` listener (models, `/mcp`) admits only these tokens: Strict JWT,
  issuer `…/realms/contoso`, audience `lab-gateway`, JWKS fetched in-cluster by the controller
  (ADR 0024). The proxy drops the token before calling upstream. Open WebUI uses listener `chat`
  with a static key (a service credential; per-user chat identity later).
- Planned (P5): token exchange (RFC 8693, #26).
- Three authorization levels: (1) tool visibility, CEL `mcpAuthorization` on `jwt` claims +
  `mcp.tool.name`; (2) the same rules per `call_tool`; (3) `contoso-hr` filters rows by the
  exchanged token's subject. Today levels 1–2 run without `jwt`: the Rovo read-tool allowlist
  (#115), with the token's read scopes as a second layer.
- Atlassian stays outside OBO: one read-only service token at the gateway (ADR 0019), so every
  caller acts as that account (the "token broker" problem).
- **Kubernetes identities:** Flux's kustomize- and helm-controller (cluster-admin, ADR 0021),
  `lab-inspector` (`view`, no Secrets), `lab-smoke` (verify agent: reads all but Secrets, changes
  nothing; `infra/k3s/manifests/lab-smoke.yaml`). VAP `lab-smoke-probes` admits in namespace
  `lab-smoke` only `hostNetwork` pods with no privilege, host paths, Secrets, tokens or ports.

## 7. Resource budget (VM, 8 GB)

Requests/limits; "k3d" = measured after start. Re-measure on the VM with `kubectl top`.

| Component | Approx. RAM |
|---|---|
| OS + k3s | 1–1.5 GB |
| agentgateway | 0.45 GB limits (controller 64/192Mi, proxy 64/256Mi; idle ~40Mi on k3d) |
| Keycloak (+ Postgres) | 1.28 GB limits (Keycloak 512Mi/1Gi ~556Mi k3d, Postgres 64/256Mi ~26Mi; frontend-URL Job 16/32Mi once per spec) |
| public-gateway proxy | 0.25 GB limits (64/256Mi); an HTTP-01 solver pod (32/64Mi) for seconds |
| Flux | 1 GB limits (source 64/256Mi, kustomize 96/384Mi, helm 64/384Mi; ~122Mi k3d) |
| cert-manager | 0.32 GB limits (controller 64/128Mi, cainjector 48/128Mi, webhook 32/64Mi; install Job 32/64Mi) |
| oauth2-proxy | 0.06 GB limits (32/64Mi; ~6Mi k3d) |
| Open WebUI + SearXNG | 0.9 GB limits (384/640Mi ~300Mi, 160/256Mi ~112Mi) |
| rovo-mcp | 0 (config on `lab-gateway`; e2e stand-in 16/32Mi) |
| OTel collector | 0.13 GB limits (64/128Mi; ~33Mi k3d); e2e Jaeger stand-in 32/96Mi |
| agentregistry (+ shared Postgres) | 0.3–0.6 GB (P7) |
| contoso-hr MCP | 0.1 GB (P6) |
| kagent | 0.5–1 GB (P8) |
| Headroom | ≥ 1.5 GB; tight from Phase 7, re-measure first |

**Namespace quotas** (`infra/k3s`, ADR 0011): `requests.memory` = `limits.memory`, 20 pods each.
They add up to 8Gi as ceilings, not reservations. A quota grows in the PR that grows its
component, with `kubectl top` numbers. Container defaults: 50m/64Mi requests, 500m/256Mi
limits, max 2Gi.

| Namespace | Quota | For |
|---|---|---|
| platform | 1.5Gi | lab-gateway, public-gateway (+ solver pods), agentregistry, shared Postgres |
| identity | 1.5Gi | Keycloak + Postgres (1280Mi; Recreate, never two Keycloaks) |
| agents | 1.5Gi | Open WebUI + SearXNG (896Mi), oauth2-proxy (64Mi), kagent (P8) |
| tools | 512Mi | contoso-hr MCP |
| observability | 512Mi | OTel collector |
| cert-manager | 768Mi | cert-manager (320Mi + install Job; room for a rolling upgrade) |
| flux-system | 1.5Gi | Flux (1Gi; room for a rolling upgrade) |
| lab-smoke | 256Mi, 10 pods | k3d smoke probes (defaults 10m/16Mi, 200m/64Mi) |

## 8. Data policy
- **Fake data only** ("Contoso Iberia": HR policies, IT runbooks, Finance, VPN tickets, Spanish
  and English). Free model tiers may train on prompts.
- Secrets: `.env` locally (gitignored), Kubernetes Secrets on the VM. Never in Git.

## 9. Versions

| Component | Version | Pinned in phase |
|---|---|---|
| k3s | v1.36.5+k3s1 (`deploy/bootstrap-vm.sh`; same image in e2e) | 1 |
| agentgateway | chart + images v1.7.0 (`oci://cr.agentgateway.dev/charts/agentgateway`, `cr.agentgateway.dev/{controller,agentgateway}:v1.7.0`); workarounds #65, #130 | 2 |
| agentgateway-crds | chart v1.7.0 (`oci://cr.agentgateway.dev/charts/agentgateway-crds`) | 2 |
| Gateway API | v1.6.3 standard (vendored in `platform/agentgateway-crds`) | 2 |
| Provider models | Groq `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`; Gemini `gemini-3.6-flash`, `gemini-3.5-flash-lite`; OpenRouter `google/gemma-4-31b-it:free` (`models.yaml`) | 2 |
| Test images | `busybox:1.37`, `curlimages/curl:8.22.0`, `nginxinc/nginx-unprivileged:1.30.6-alpine` (llm-mock, Rovo stand-in), `nginxinc/nginx-unprivileged:1.29-alpine` (`infra/k3s`), `jaegertracing/jaeger:2.23.0` | 1, 2, 3 |
| OpenCode | 1.19.5 (`clients/opencode/VERSION`, read by `lab setup` and `lab doctor`) | 0 |
| OTel collector | chart `opentelemetry-collector` 0.178.2 (`oci://ghcr.io/open-telemetry/opentelemetry-helm-charts/opentelemetry-collector`), image `otel/opentelemetry-collector-k8s:0.163.2` | 3 |
| Keycloak | `quay.io/keycloak/keycloak:26.8.2@sha256:723b1d6e254c0fc96d5cffec860c7e0744d6a3277822b865bb538cf891575e41`; Postgres `postgres:18.6-alpine3.24@sha256:9ba53c7d41ea093baf5c1ba635ba5434c4f979880527d49bb7d9237d3193085b`; Job `curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777` | 3b, 4b |
| cert-manager | chart + images v1.21.3 (`oci://quay.io/jetstack/charts/cert-manager`, `quay.io/jetstack/cert-manager-{controller,cainjector,webhook,startupapicheck,acmesolver}:v1.21.3`); e2e `ghcr.io/letsencrypt/pebble:2.10.2@sha256:ef457163cc618d6a7ab44914b01127dc2800b7257a28dadbc6ddc1aa6ecdfbfb` | 3b |
| oauth2-proxy | `quay.io/oauth2-proxy/oauth2-proxy:v7.15.6@sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048` | 3b |
| Open WebUI | `ghcr.io/open-webui/open-webui:v0.13.3-slim@sha256:8faf917243afee55e042b10ddc08ed6ae6fa9c62522c7e14d81e7cf2922325ae` | 3b |
| SearXNG | `searxng/searxng:2026.11.9-57ff753ad@sha256:287af61f1a13e86d02974fcde91a3413a9945788de38b61ffbc491d81a19bcc2` (rolling, date tag) | 3b |
| Atlassian Rovo MCP | `https://mcp.atlassian.com/v2/mcp` (StreamableHTTP, API-token Basic auth; confirmed on the VM, #111). Allowed tools: `searchJiraIssuesUsingJql`, `getJiraIssue`, `getJiraCurrentUser`, `searchConfluence`, `getConfluenceContent`, `listConfluenceSpaces` | 4 |
| Flux | v2.10.0: `ghcr.io/fluxcd/source-controller:v1.10.1`, `kustomize-controller:v1.10.1`, `helm-controller:v1.7.1`; e2e registry `registry:3.0.0`. Sole delivery path on the VM (no SSH push) | 4b |
| agentregistry | TBD | 7 |
| kagent | TBD | 8 |

**Laptop** (WSL2, Ubuntu 26.04; `.wslconfig` `memory=6GB`, `processors=6`, `swap=2GB`;
`/etc/wsl.conf` `appendWindowsPath=false`): git 2.53.0 (apt), nvm v0.40.8 (tag-pinned script),
Node v26.13.0 LTS (`nvm alias default`), opencode 1.19.5 (`npm i -g opencode-ai@1.19.5`),
python3 ≥ 3.10 (apt, stdlib only), gh 2.103.3 (apt, not pinned), kubectl v1.36.6 (pkgs.k8s.io +
`apt-mark hold`), helm v4.3.1 (sha256 verified), claude 2.1.316 (auto-updates).

**Test tooling** (`scripts/install-tools.sh`, SHA-256 pinned): kubectl v1.36.6, helm v4.3.1,
k3d v5.8.3 (`rancher/k3s:v1.36.5-k3s1`), kubeconform v0.7.0, gitleaks 8.28.0, shellcheck v0.11.0,
flux v2.10.0, PyYAML 6.0.3, mermaid-cli 11.4.2.

## 10. Open questions
- Do Atlassian Free plans support space-level restrictions for permission tests?
- Which agentgateway features are open source vs Enterprise (e.g., gateway-issued OBO with `act`)?
- Does OpenCode emit useful OTel traces, or only the gateway? Web searches (OpenCode, Open
  WebUI) bypass the gateway until search is an MCP tool (P6).
- Catalog → OpenCode sync: `arctl configure` doesn't list OpenCode (P7).
- Keycloak RAM on the VM: acceptable, or dev mode with an embedded DB?
- **Control-plane API + UI** (after Phase 9): self-service for agents, tools, aliases, policies.

## 11. Decisions
See `docs/adr/` (0001–0025).
