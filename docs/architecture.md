# Architecture — AI Platform Lab

> Living document, kept current by the workflow: any PR that adds or changes a component, flow,
> namespace, network path or pinned version updates the matching diagram and tables here in the
> same PR (`implement` skill step 6; the `reviewer` blocks it otherwise; CI checks components
> and versions are listed). Diagrams are Mermaid; GitHub renders them, also on mobile.
> Last updated: 2026-11-12 (OpenCode's `lab-tools` MCP on the gateway, catalog linked by `lab setup`, #116).

## 1. Purpose
Build a miniature enterprise AI platform to learn each layer hands-on:
model gateway, identity and OBO, MCP gateway, catalog, agent runtimes, observability, governance.
Constraints: **€0 cost**, **fake data only**, a **4 vCPU / 8 GB** VM, a modest Windows laptop.

## 2. Overview

### 2.1 Platform (target state)

Solid boxes are live on the VM; dashed boxes are planned (phase in brackets). agentgateway is
live as controller + proxy (`lab-gateway`, #10) serving the model aliases `coder`, `fast` and
`judge` (#50), each a failover chain across providers (#11); only the proxy leaves the cluster (public
443). The laptop reaches it through an SSH tunnel to a loopback-only NodePort (#51, #52). Its auth and
MCP features arrive in the phases shown. The OTel collector is live in `observability` (#13): it
takes OTLP only from pods labelled `lab.ai/otel-client=true` and from the gateway proxy (4317), and is the only pod there with
egress (public 443, to Grafana Cloud). The proxy traces every request to it over OTLP gRPC
4317 (#14, metadata only, ADR 0014), and the collector scrapes the proxy's Prometheus metrics on
15020 every 30 s, ≤ 1000 series (#71). Dashed edges are planned too. The seven
namespaces are live (`infra/k3s`, ADR 0011): Pod Security `baseline` enforced, memory quota
shown in each label. Each is default-deny (#8): no ingress, no egress except DNS to CoreDNS, so
every edge below needs its own allow policy, shipped with its component.
The only public entry is live (#80, ADR 0016): a second Gateway `public-gateway` with its own
proxy, a LoadBalancer on :80/:443. :443 terminates TLS with a Let's Encrypt certificate for
`auth.lab.xmunoz.dev` and `code.lab.xmunoz.dev` (cert-manager, HTTP-01 through the :80 listener);
:80 answers everything else with a 301 to https. `auth.lab` serves only `/realms/lab-admin` and
`/resources` from Keycloak; `code.lab` (every path) goes to oauth2-proxy in `agents` (#82), which
sends only logged-in requests on to Open WebUI (ADR 0018). The proxy's only egress is Keycloak,
oauth2-proxy, the solver pods and xDS. `lab-gateway`, the model API
and the Keycloak admin console stay private. cert-manager runs in its own namespace `cert-manager`
with egress to the API server, public 443 (ACME) and port 80 for its HTTP-01 self-check (public
IPs, the ServiceLB pod or the proxy).
Open WebUI and SearXNG are live in `agents` (#88): Open WebUI calls only the gateway and SearXNG,
admits only `lab.ai/chat-client=true` pods (oauth2-proxy), and SearXNG is the only pod there
with internet egress (public 443). oauth2-proxy is live in `agents` (#82): the OIDC code flow with
PKCE against realm `lab-admin` (password + TOTP), a 12 h cookie on `code.lab` only, and
`X-Forwarded-Email` from the session (a client's copy is stripped). It admits only the
`public-gateway` proxy, and redeems codes and fetches JWKS from Keycloak's Service, never through
the public entry. Keycloak is live in `identity` (#79) with its own Postgres
(1Gi PVC): issuer `https://auth.lab.xmunoz.dev`, realm `lab-admin` from Git (no users, TOTP
required, brute-force lockout). It admits only `lab.ai/keycloak-client=true` pods (#80's proxy,
#82's oauth2-proxy, from `identity`, `platform`, `agents`) and the tunnel's NodePort 30081 (admin
console); its only egress is its Postgres. On the laptop, the `lab`
harness (#83, ADR 0017) is live: it writes the OpenCode config, links `catalog/` agents and skills
into it (#116), opens the tunnel and checks the path, including an MCP `initialize` on `/mcp`.
OpenCode's `lab-tools` MCP server is the gateway's `/mcp`, with its tools denied for every agent
that doesn't allow them (`build` and `plan` never see the schemas).
Atlassian Rovo MCP is live behind `lab-gateway` at `/mcp` (#114, ADR 0019): the proxy injects the
read-only token from Secret `atlassian-mcp` over its existing public-443 egress, and clients
hold no Atlassian credential. The gateway lists and allows only six read tools (#115, a CEL
MCP authorization rule on `mcp.tool.name`), and sets the site (`cloudId`) on every call from
the owner's ConfigMap `flux-system/lab-settings`, substituted by Flux (#129, #139, ADR 0020).
Flux (source, kustomize and helm controllers, ADR 0021) is installed in `flux-system` (#136):
egress to the API server, source-controller → public :22/:443, and the two appliers → the
artifact port only. Its `install.sh` generates the deploy key on the VM and applies `clusters/vm`
(#137); it pulls `main` with that read-only deploy key. Since #138 it applies `infra/k3s` and,
through HelmReleases, `agentgateway-crds` and `cert-manager`; since #139 also `observability`
(HelmRelease `otel-collector`), `agentgateway` (HelmRelease plus Gateway, models and policies)
and `rovo-mcp`; since #140 `keycloak` (its master frontend URL set by a Job, not an exec). Charts
come from their OCI registries (public :443). Owner values that Flux
writes into manifests come from one ConfigMap, `flux-system/lab-settings` (#139, #152).

```mermaid
flowchart LR
  subgraph laptop["Laptop · WSL2"]
    oc["OpenCode<br/>aliases coder · fast · judge<br/>jira-scout (read-only, lab-tools)"]
    lab["lab harness<br/>setup · tunnel · doctor<br/>login [P5] · sync [P7]"]
  end
  subgraph phone["Phone · 5G"]
    ph["Browser"]
  end

  subgraph vm["VM · k3s · every lab namespace default-deny, DNS only, plus explicit allows"]
    subgraph ns_platform["ns: platform · quota 1.5Gi"]
      gwc["agentgateway controller<br/>Gateway API · xDS"]
      gw["agentgateway proxy · lab-gateway<br/>aliases coder · fast · judge<br/>/mcp → Rovo MCP<br/>JWT · CEL authz · token exchange [P5,6]"]
      pgw["agentgateway proxy · public-gateway<br/>LoadBalancer :443 TLS Let's Encrypt<br/>:80 ACME + 301 to https"]
      reg["agentregistry<br/>catalog [P7]"]
      pg[("Postgres<br/>shared [P5,7]")]
    end
    subgraph ns_identity["ns: identity · quota 1.5Gi"]
      kc["Keycloak 26.8 · issuer auth.lab.xmunoz.dev<br/>realm lab-admin (TOTP) · contoso, STS [P5]"]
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
      probes["smoke probes<br/>only while a smoke runs"]
    end
    verifyag["lab-verify · systemd timer (#142)<br/>Flux Ready → smokes → vm-smoke"]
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
  pgw -- "auth.lab: /realms/lab-admin · /resources only" --> kc
  pgw -- "code.lab: all paths :4180" --> o2p
  cm -- "ACME orders · egress: public :443" --> le
  le -- "HTTP-01 :80 → solver route" --> pgw
  o2p -- "token · JWKS in-cluster :8080<br/>(keycloak-client)" --> kc
  o2p -- "logged-in only · X-Forwarded-Email<br/>(chat-client) :8080" --> owui
  owui -- "aliases :80 (gateway-client)" --> gw
  owui -- "search JSON :8080" --> sx
  sx -- "egress: public :443 only" --> web
  oc -. "websearch (OPENCODE_ENABLE_EXA)" .-> exa
  lab -- "config · catalog links · SSH tunnel · doctor" --> oc
  oc -- "SSH tunnel → 127.0.0.1:30080<br/>/v1 aliases · /mcp lab-tools · JWT [P5]" --> gw
  lab -- "SSH tunnel → 127.0.0.1:30081 · admin console" --> kc
  gw -- "MCP /mcp · read-only service token<br/>6 read tools allowlisted (CEL)<br/>egress: public :443 only" --> atl
  gw -- "aliases → failover chains<br/>egress: public :443 only" --> llm
  gw -. "exchanged token [P6]" .-> hr
  gw -. "JWKS · token exchange [P5]" .-> kc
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
  flux -- "applies infra/k3s (all namespaces)<br/>HelmRelease agentgateway-crds" --> ns_platform
  flux -- "HelmRelease cert-manager" --> cm
  flux -- "HelmRelease otel-collector" --> otel
  flux -- "HelmRelease agentgateway · Gateway, models, policies<br/>rovo-mcp (cloudId from lab-settings)" --> gwc
  flux -- "Keycloak, Postgres<br/>Job: master frontendUrl" --> kc
  flux -- "Gateway public-gateway · Certificate<br/>ClusterIssuers · auth route" --> pgw
  flux -- "oauth2-proxy · code route" --> o2p
  flux -- "Open WebUI (PVC never pruned) · SearXNG" --> owui
  verifyag -- "every smoke.sh as lab-smoke<br/>(no Secrets, probe pods)" --> probes
  verifyag -- "commit status vm-smoke · fix: issue" --> gh

  classDef planned stroke-dasharray: 5 4
  class reg,pg,hr,ka,verifyag planned
```

### 2.2 Delivery: how a change reaches the VM (ADRs 0007–0009)

```mermaid
flowchart TD
  idea["Idea / phase task"] -- "/spec with owner" --> issue["Issue: ready<br/>(or human-task → owner)"]
  issue -- "/implement · /nightly" --> plan["Plan comment<br/>planner agent for M"]
  plan --> build["Smoke check first,<br/>then config (component contract)"]
  build --> local["check.sh + e2e.sh<br/>throwaway k3s in Docker"]
  local --> rev["reviewer agent"]
  rev -- "blocking findings" --> build
  rev --> pr["PR"]
  pr --> ci["CI: static checks · guard ·<br/>e2e on k3d: install deps + dependents,<br/>smoke changed only"]
  ci -- "red" --> build
  ci --> guarded{"guarded path?"}
  guarded -- "yes" --> owner["owner adds human-approved"]
  guarded -- "no" --> merge["Automerge (squash)"]
  owner --> merge
  merge --> deploy["Deploy workflow → SSH<br/>forced command: ssh-entry → deploy.sh"]
  merge -- "≤ 1 min" --> fluxpull["Flux on the VM pulls main, applies<br/>clusters/vm + Flux-managed components"]
  deploy --> vmrun["every smoke.sh (Flux applies every component, #141)<br/>+ Flux bootstrap if flux-system isn't Ready"]
  fluxpull -- "smokes check Flux Ready<br/>at main@sha1:&lt;merge&gt;" --> vmrun
  vmrun -- "green" --> done["Deployed · issue closed"]
  vmrun -- "red" --> rollback["rollback + inspect workflow<br/>→ fix: issue"]
  rollback --> issue
  nightly["Nightly e2e --all on main<br/>(smokes every component)"] -- "red" --> bug["fix: issue<br/>bug · ready · priority:high"]
  bug --> issue
  fluxpull -- "every minute: Ready at the commit?" --> verify["lab-verify timer on the VM (#142; runs once<br/>#143 adds the token): every smoke.sh as lab-smoke"]
  verify -- "vm-smoke success" --> done
  verify -- "vm-smoke failure → fix: VM smoke failed<br/>(Flux messages · smoke tail · inspect)" --> bug
```

Flux (#136, ADR 0021) replaces the SSH push in Phase 4b. e2e already proves it on k3d: the
working tree is pushed to a local registry as an OCI artifact and Flux applies a fixture from it.
On the VM, `platform/flux/install.sh` bootstraps it through this same push path (#137): it
generates the deploy key on the VM, prints the public key for the owner to add in GitHub, and
applies `clusters/vm`. `deploy.sh` skips the components listed
in `clusters/vm/components` (`infra/k3s`, `agentgateway-crds`, `cert-manager` since #138;
`observability`, `agentgateway`, `rovo-mcp` since #139, `keycloak` since #140,
`public-gateway`, `oauth2-proxy`, `open-webui` since #141) and still smokes them; their smokes
check that Flux is Ready at the commit being deployed. Since #141 every component is on Flux, and
once Kustomization `flux-system` is Ready (Flux applies itself from `main`) `deploy.sh` skips
`platform/flux/install.sh` too: a deploy applies nothing, it waits for `flux-system` at the commit
and runs the smoke checks. A red
deploy's rollback re-runs the previous release, but it can't undo what Flux applied from `main`:
for Flux-managed components only a revert PR (or HelmRelease remediation) rolls back (ADR 0021).
On a rebuilt VM, `deploy.sh` installs `infra/k3s` and Flux first; the rest arrives through Flux
once the owner adds the new deploy key.

**Drift rule** (#145, proven on k3d by `platform/flux/smoke.sh`). A hand-made `kubectl` change is:

- **reverted** within the 10 min interval (or at once on a forced reconcile) when Flux applied
  that field: kustomize-controller re-applies it, helm-controller's drift detection
  (`driftDetection.mode: enabled`) restores the release's value. e2e: a scale to 0 and an edited
  memory limit both come back.
- **kept** when Flux never set the field: a label added by another tool or controller stays,
  and so does any hand-added label on a Helm-managed object.
  - Exception: kustomize-controller takes over `kubectl`'s own field managers (`kubectl edit`,
    `label`, `patch`, …), so what plain `kubectl` adds to an object a Kustomization applies is
    dropped too (Flux's documented behaviour). e2e asserts both, so an upgrade changing it shows.
- **re-created** when the whole object is deleted.

So "Git is the only way in" holds for what Git says, not for what it leaves out.

**Verify agent** (#142, ADR 0021). `deploy/verify.sh` runs every minute on the VM
(`lab-verify.timer`, user `labverify`, outbound only). When GitRepository `lab` reaches a new commit
it posts commit status `vm-smoke` `pending`, waits (up to 15 min) until every Kustomization and
HelmRelease is Ready at it, fetches Flux's artifact of that commit from source-controller (sha256
checked), and runs every `smoke.sh` in dependency order as ServiceAccount `lab-smoke`: `success`,
or `failure` naming the first failed component plus an issue `fix: VM smoke failed on <sha7>`
(gitleaks-scanned). `lab-smoke` reads everything but Secrets and may only start and exec into
probe pods in the lab namespaces; node-side probes run in namespace `lab-smoke` (§6). It runs
next to the Deploy workflow's smokes until #146 removes those.

PR and push CI smoke only the changed components; their dependencies and dependents are
installed (proving they still come up) but not smoke-tested. The nightly `E2E nightly` workflow smokes everything on `main`
and opens (or comments on) a `fix: e2e --all failed on <sha>` issue when it fails (#94).

## 3. Components

| Component | Role | Where | Phase |
|---|---|---|---|
| WSL2 (Ubuntu) | Same Linux toolchain as the VM | Laptop | 0 |
| Claude Code | Builds the lab from `ready` issues (ADR 0007) | Cloud sessions / laptop | 0 |
| GitHub | Code, issues, Projects board, PRs | SaaS | 0 |
| GitHub Actions | CI: static checks + e2e on throwaway k3s, smoking changed components (ADR 0009); nightly full e2e (`e2e-nightly.yml`); deploy over SSH (ADR 0008) | SaaS | 1 |
| k3s | Single-node Kubernetes; `infra/k3s` adds the lab namespaces, LimitRanges, quotas, Pod Security (ADR 0011) and default-deny NetworkPolicies with DNS only (#8); applied by Flux since #138 (Kustomization `infra-k3s`); namespace `lab-smoke` and the verify identity's RBAC + admission policies (#142) | VM | 1 |
| Verify agent | `deploy/verify.sh` on a systemd timer (#142): Flux Ready at a new commit → every smoke as `lab-smoke` → commit status `vm-smoke`, `fix:` issue on red | VM | 4b |
| agentgateway | One front door: LLM + MCP + A2A, failover, authz, token exchange. Kubernetes mode in `platform`: controller + proxy of Gateway `lab-gateway` (#10); model aliases `coder`, `fast`, `judge` as public virtual models over `Internal` provider models, the only pod with egress to the model providers (#50; the collector and SearXNG have their own public-443 egress); each alias a failover chain with health-based eviction and a listener retry (#11), and a 30 s backend timeout so a hung provider fails over too (#107); every request traced to the OTel collector, metadata only (#14); Prometheus metrics on 15020 scraped by the collector (#71); applied by Flux since #139 (Kustomization with health checks + HelmRelease, release adopted) | VM | 2, 5, 6 |
| agentgateway-crds | Gateway API v1.6.3 (standard channel, vendored) + agentgateway CRDs; installed before agentgateway (#10); applied by Flux since #138 (Kustomization + HelmRelease, release adopted) | VM | 2 |
| Free model APIs | Zero-cost inference (Groq, Gemini; OpenRouter `:free` as last resort), no card on any account | SaaS | 2 |
| OpenCode | Interactive agent runtime (coding + info agents; `jira-scout`: read-only over `lab-tools`, #18) | Laptop | 2, 4 |
| lab harness | `clients/lab/lab.py` (Python stdlib): `setup` (pinned OpenCode, config from the repo template, web search on, sharing and auto-update off), `tunnel` (SSH control socket, 8080 → gateway, 8081 → Keycloak admin), `doctor` (#83); `setup` links `catalog/agents` and `catalog/skills` into `~/.config/opencode/` and `doctor` sends an MCP `initialize` to `/mcp` (#116); later signs in (P5) and syncs the catalog from the registry (P7). Convenience, not control (ADR 0017) | Laptop | 3b, 5, 7 |
| public-gateway | Second agentgateway Gateway with its own proxy (`platform/public-gateway`, #80), the lab's only public entry: LoadBalancer :443 terminating TLS for `auth.lab.xmunoz.dev` and `code.lab.xmunoz.dev`, :80 for ACME challenges and a 301 to https; `auth.lab` routes only `/realms/lab-admin` and `/resources` to Keycloak with `X-Forwarded-*` set; proxy egress Keycloak, oauth2-proxy (`code.lab`, #82), solver pods and xDS only (ADR 0016); applied by Flux since #141 (Kustomization with health checks: Gateway Programmed, proxy Available, Certificate Ready) | VM | 3b |
| Flux | GitOps agent (`platform/flux`, #136, ADR 0021): source, kustomize and helm controllers in `flux-system`, the untouched `flux install --export` plus lab patches; VM root `clusters/vm` (GitRepository `lab` over SSH, Kustomizations `flux-system` and `lab-root`) applied by `install.sh` with a deploy key generated on the VM (#137); e2e applies an OCI artifact of the working tree from a local k3d registry | VM | 4b |
| cert-manager | Let's Encrypt certificates for `public-gateway` (`platform/cert-manager`, #80): chart in its own namespace, HTTP-01 through the Gateway (`gatewayHTTPRoute` solver; Squarespace DNS has no API); ClusterIssuers `letsencrypt-staging`/`-prod`; Pebble stands in for Let's Encrypt in e2e; applied by Flux since #138 (Kustomization + HelmRelease, release adopted) | VM | 3b |
| oauth2-proxy | Login in front of Open WebUI at `code.lab.xmunoz.dev` (`platform/oauth2-proxy`, #82): provider `keycloak-oidc`, realm `lab-admin` (password + TOTP), client `opencode-web`, PKCE S256, cookie `Secure`/`HttpOnly`/`SameSite=Lax` on `code.lab` for ≤ 12 h; sets `X-Forwarded-Email` from the session and strips a client's copy; token and JWKS from Keycloak's Service; ingress the `public-gateway` proxy only, egress Keycloak + Open WebUI. agentgateway v1.7.0 has no browser-login policy in Kubernetes mode; applied by Flux since #141 (Kustomization, waits for the route's ResolvedRefs) | VM | 3b |
| Open WebUI | Hosted chat for the phone (`platform/open-webui`): the gateway aliases, web search via SearXNG, no code execution or plugins, history on a 1Gi PVC; trusts only oauth2-proxy's `X-Forwarded-Email`, admin `owner@lab.xmunoz.dev`; egress lab-gateway + SearXNG only (ADR 0018, #88); applied by Flux since #141 (Kustomization, PVC never pruned) | VM | 3b |
| SearXNG | Keyless metasearch for Open WebUI's web search, in `platform/open-webui`; the only `agents` pod with internet egress (public 443) | VM | 3b |
| OTel collector | Receives OTLP traces and metrics from pods labelled `lab.ai/otel-client=true` and the gateway proxy (4317 only, #14), scrapes the proxy's metrics on 15020 every 30 s with drop rules (#71), and exports them to Grafana Cloud with the token from Secret `grafana-cloud-otlp`; egress public 443 only (#13). Upstream chart in `observability`, no logs, metadata only (ADR 0014); applied by Flux since #139 (Kustomization + HelmRelease, release adopted) | VM | 3 |
| Grafana Cloud (free) | Trace/metrics backend | SaaS | 3 |
| rovo-mcp | Atlassian Rovo MCP behind `lab-gateway` at `/mcp` (`platform/rovo-mcp`, #114): `AgentgatewayBackend lab-mcp` (MCP target `https://mcp.atlassian.com/v2/mcp`, `prefixMode: Never`) + HTTPRoute; the proxy writes `Authorization` from Secret `atlassian-mcp` as-is, overriding the client's; traced, metadata only. `AgentgatewayPolicy rovo-mcp-read-tools` (#115) lists and allows only six read tools; `rovo-mcp-tenant` (#129, ADR 0020) sets every call's `cloudId` from ConfigMap `flux-system/lab-settings` (Flux `postBuild.substituteFrom`, #139) and hides it from tool schemas. Config on the proxy, no pods (ADR 0019); applied by Flux since #139 (Kustomization with health checks) | VM | 4 |
| Atlassian Free | Fake Jira + Confluence ("Contoso Iberia", fixtures in `data/fake-contoso/`, loaded once by the owner with `load.py` and a 1-day write token) + Rovo MCP, reached only through `lab-gateway` `/mcp` with a read-only scoped token from Secret `atlassian-mcp` (live, #114); read tools allowlisted at the gateway (live, #115: `rovo-mcp-read-tools`, CEL on `mcp.tool.name`); site set by the gateway from ConfigMap `lab-settings` (#129, #139, ADR 0020) (ADR 0019) | SaaS | 4 |
| Keycloak | Identity provider, one issuer `https://auth.lab.xmunoz.dev`, own Postgres (`platform/keycloak`, #79): realm `lab-admin` (owner, TOTP, client `opencode-web`) in 3b; admin console via the tunnel only (NodePort 30081); applied by Flux since #140 (Kustomization, PVC never pruned), master's frontend URL set by a curl Job, not an exec; realm `contoso`, roles, RFC 8693 token exchange in 5 | VM | 3b, 5 |
| contoso-hr MCP | Our own MCP server to test OBO + data-level rules | VM | 6 |
| agentregistry | Catalog of MCP servers, skills, prompts, agents | VM | 7 |
| kagent | Runtime for unattended agents with own identity | VM | 8 |
| Evals | Golden sets + LLM judge + CI gate; Phase 4 baseline: `evals/jira-scout/` golden set + laptop runner | Repo/CI | 4 (baseline), 9 |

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

### A. Interactive coding with failover (Phase 2–3)

Live (#50, #51, #11): the laptop reaches the gateway through the SSH tunnel (§5b). `model=coder`
is a failover chain `gemini-flash` → `gemini-flash-lite` → `openrouter-gemma`; unknown or
concrete model names get 404.

What v1.7.0 actually does:
- A 429 or 5xx evicts that model for 30 s, longer on repeats.
- A provider that hangs is cut by a 30 s backend timeout on the listener (#107). The attempt has
  no response, which the health condition counts as unhealthy (`!has(response.code)`), so it is
  evicted and retried like a 429. Streamed replies are never cut once their headers arrive.
- The listener's retry policy re-sends the request to the next priority.
- With a fixed `duration` the provider's `Retry-After` is **ignored**, although the docs say
  otherwise.
- A request body over 64 KiB isn't buffered for retry, so that one request gets the 429; later
  ones fail over.
- OpenCode's tools carry `exclusiveMinimum`, which v1.7.0 forwards to Gemini
  (`vertex_gemini.rs` `ALLOWED_SCHEMA_FIELDS`) and Gemini rejects. A per-model transformation on
  the two Gemini models strips it (#65). Remove it once a release fixes the allowlist.
- On the Groq models, the `reasoning_content` that OpenCode sends back on later turns is dropped
  per model (#67), because Groq rejects it.
- OpenCode's last step ends the request with an assistant message, which Gemini rejects; the
  two Gemini models re-send a trailing assistant message as `user` (#130).

Traces (#14): one server span per request, with one client span per upstream attempt (the 429
and the retry below). The span carries the alias (`agw.ai.original_model`), the provider model
that served it (`gen_ai.request.model`), tokens and latency, never prompt or reply text (ADR 0014).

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
  P1-->>GW: 429 Too Many Requests (Retry-After ignored), or no answer within 30 s (#107)
  Note over GW: health policy evicts P1 for 30 s
  Note over GW: retry policy: 500 ms backoff, then retry (body ≤ 64 KiB)
  GW->>P2: retry on next priority
  P2-->>GW: 200
  GW-->>OC: 200 (alias hides the provider)
  Note over GW: next requests go to P2 until P1's eviction ends
  GW-)OT: span (OTLP gRPC): alias, provider model, tokens, latency, attempts
  OT->>GW: scrape /metrics :15020 every 30 s: requests per alias, tokens and latency per model
```

### B. Info agent over fake Atlassian (Phase 4, ADR 0019)

Live (#114, #115, #116, #18). `jira-scout` runs on `coder`, stops after 8 steps and sees only
the six allowlisted tools (agent file, convenience); the gateway enforces them. The laptop holds no
Atlassian credential: the gateway injects a read-only scoped token (overriding any
`Authorization` the client sends) and lists and allows only read tools: other tools are dropped
from `tools/list`, and a `tools/call` of one is denied before it reaches Rovo. The gateway also
sets the Atlassian site (`cloudId`) on every call from ConfigMap `lab-settings` (#129, ADR 0020):
agents never know it and can't choose another.

```mermaid
sequenceDiagram
  autonumber
  participant U as Owner
  participant JS as jira-scout (OpenCode, read-only)
  participant GW as agentgateway (lab-gateway)
  participant RV as Atlassian Rovo MCP
  U->>JS: "my open VPN tickets?"
  JS->>GW: model call (alias coder, via SSH tunnel)
  JS->>GW: MCP tools/list · tools/call on /mcp (no credential)
  GW->>GW: guardrail sets cloudId (Flux put lab-settings' value in the policy, #129, #139)
  GW->>GW: CEL allowlist on tool name: read tools only (#115)
  GW->>RV: call + Authorization from Secret atlassian-mcp (read scopes)
  RV-->>GW: issues + pages (as the token's account)
  GW-->>JS: result (span: tool name, no arguments)
  JS-->>U: answer citing issue keys and page titles
```

### C. Governed tool call with OBO (Phases 5–6)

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
  GW->>GW: validate issuer, audience, JWKS
  GW->>GW: CEL level 1: hide tools Marta may not see
  GW-->>OC: tools without get_salary_bands
  OC->>GW: tools/call get_my_absences
  GW->>GW: CEL level 2: per-call check
  GW->>KC: token exchange RFC 8693 (subject=Marta's JWT, audience=contoso-hr)
  KC-->>GW: narrow token for contoso-hr
  GW->>HR: call with exchanged token
  HR->>HR: level 3: filter rows by token subject
  HR-->>GW: Marta's absences only
  GW-->>OC: result (every hop traced with user identity)
```

### D. Unattended agent (Phase 8)

```mermaid
sequenceDiagram
  autonumber
  participant SCH as Schedule (kagent)
  participant AG as digest agent
  participant KC as Keycloak
  participant GW as agentgateway
  participant GH as GitHub
  SCH->>AG: nightly run
  AG->>KC: client credentials (own service identity)
  KC-->>AG: token (least privilege)
  AG->>GW: model + read-only Jira tools (step/budget limits)
  GW-->>AG: new tickets + summary
  AG->>GH: post digest as issue comment
  Note over AG,GW: traces show the agent identity, not the owner's
```

### E. Phone login to the hosted chat (Phase 3b)

Live (#82). Keycloak and oauth2-proxy never talk through the public entry: the browser carries
the redirects, and oauth2-proxy redeems the code at Keycloak's Service.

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
  O-->>B: 302 to auth.lab …/auth (client opencode-web, PKCE S256 challenge) + CSRF cookie
  B->>PG: GET https://auth.lab.xmunoz.dev/realms/lab-admin/…/auth
  PG->>KC: /realms/lab-admin only
  KC-->>B: login page: password, then TOTP (enrol on first login)
  B->>KC: password + TOTP (via public-gateway)
  KC-->>B: 302 to code.lab/oauth2/callback?code=…
  B->>O: GET /oauth2/callback (via public-gateway)
  O->>KC: redeem code + PKCE verifier at keycloak.identity.svc:8080 (in-cluster)
  O->>O: verify ID token: issuer https://auth.lab…, aud opencode-web, JWKS from the Service
  O-->>B: 302 to / + session cookie (Secure, HttpOnly, SameSite=Lax, code.lab only, ≤ 12 h)
  B->>O: GET / (via public-gateway)
  O->>W: request with X-Forwarded-Email from the session (client copies stripped)
  W-->>B: chat UI, signed in as that email
  Note over O,W: no session: / → 302 to login, /api/* → 401 · only oauth2-proxy may connect to Open WebUI
```

## 5b. VM access paths (ADRs 0008, 0010, 0012)

The only inbound port is SSH. The gateway's NodePort and Keycloak's admin NodePort (30081, #79)
answer on the VM's loopback only (k3s
kube-proxy `nodeport-addresses=127.0.0.1/32`, #51), so the laptop reaches it through an SSH
tunnel on the owner's own login. The deploy key is `restrict`ed and can't forward ports. The
API-server tunnel stays skipped (#7, ADR 0011). `deploy.sh` stops before installing anything,
Flux included, until k3s runs with that arg (`check-nodeports.sh`; #52 re-runs the bootstrap).
Since #139 Flux applies the NodePort itself from `main`, so the arg is the boundary: smoke checks
it after every deploy and proves every non-loopback address refuses :30080 (#51 AC4).

Public HTTPS (#80, ADR 0016): `public-gateway` is a LoadBalancer on :80/:443, with no NodePorts.
k3s ServiceLB binds host ports before ufw sees the traffic, so the control is which Service is a
LoadBalancer (smoke: only `public-gateway`), and the Deploy workflow checks from the internet
that SSH, 80 and 443 answer, the API, kubelet, NodePorts and in-cluster ports don't, `http://`
redirects, `/admin/` is 404 and the certificate covers both names.

```mermaid
flowchart LR
  subgraph internet["Internet"]
    gha["GitHub Actions<br/>Deploy · Inspect"]
    ghapi["GitHub API<br/>commit statuses · issues"]
    lap["Owner laptop<br/>OpenCode → localhost:8080"]
    br["Browser · phone<br/>auth.lab · code.lab"]
    le["Let's Encrypt<br/>HTTP-01 validation"]
  end
  subgraph vm["VM (ufw: inbound SSH only; 80/443 via ServiceLB)"]
    sshd["sshd + fail2ban"]
    entry["ssh-entry (root-owned)<br/>deploy · inspect · status"]
    api["k3s API :6443<br/>(not public)"]
    np["NodePort lab-gateway-nodeport<br/>127.0.0.1:30080 only"]
    gw["agentgateway proxy<br/>lab-gateway :80 (ns platform)"]
    npk["NodePort keycloak-nodeport<br/>127.0.0.1:30081 only"]
    kc["Keycloak :8080 (ns identity)<br/>admin hostname localhost:8081"]
    slb["ServiceLB<br/>host :80 · :443"]
    pgw["agentgateway proxy<br/>public-gateway (ns platform)"]
    o2p["oauth2-proxy :4180<br/>(ns agents)"]
    verify["lab-verify timer<br/>(user labverify, #142)"]
    sc["source-controller<br/>artifact (ns flux-system)"]
  end
  gha -- "deploy key (restrict, forced command)" --> sshd --> entry
  entry -- "lab-deployer (cluster-admin)<br/>lab-inspector (view)" --> api
  verify -- "lab-smoke (probes, no Secrets)<br/>lab-inspector (view)" --> api
  verify -- "ClusterIP, sha256 checked" --> sc
  verify -- "HTTPS out: fine-grained token<br/>statuses + issues, this repo" --> ghapi
  lap -- "ssh -N -L 8080:127.0.0.1:30080<br/>(owner's SSH login)" --> sshd
  sshd -- "tunnel to loopback" --> np
  np -- "kube-proxy DNAT · policy lab-gateway-nodeport" --> gw
  lap -- "ssh -N -L 8081:127.0.0.1:30081<br/>(admin console)" --> sshd
  sshd -- "tunnel to loopback" --> npk
  npk -- "kube-proxy DNAT · policy keycloak (from 10.42.0.1)" --> kc
  br -- "HTTPS :443 · HTTP :80 → 301" --> slb
  le -- "HTTP :80 /.well-known/acme-challenge" --> slb
  slb -- "policy public-gateway-proxy" --> pgw
  pgw -- "/realms/lab-admin · /resources only<br/>(keycloak-client label)" --> kc
  pgw -- "code.lab · policy oauth2-proxy" --> o2p
  classDef planned stroke-dasharray: 5 4
  class verify planned
```

## 6. Identity and access (target state)
- IdP: **Keycloak** (Entra Free added later as a second IdP to learn Entra OBO specifics).
- Live (3b, #79, #82): realm **`lab-admin`**, the owner only (password + TOTP). oauth2-proxy (client
  `opencode-web`) logs browsers in for `code.lab`; Open WebUI trusts its `X-Forwarded-Email` and
  only it may connect. No roles yet: any `lab-admin` user passes the login; Open WebUI makes
  `owner@lab.xmunoz.dev` admin and any other email `pending`.
- Fake users: **Ana** (hr), **Luis** (finance), **Marta** (employee).
- Three authorization levels:
  1. Tool visibility — CEL `mcpAuthorization` rules on `jwt` claims + `mcp.tool.name`.
  2. Per-call check — same rules evaluated on each `call_tool`.
  3. Data-level — `contoso-hr` filters rows by the subject of the exchanged token.
- Live before identity (#115): levels 1 and 2 without `jwt`, a CEL allowlist of Rovo's six read
  tools (`platform/rovo-mcp/manifests/tool-allowlist.yaml`). The token's read scopes are the
  second layer.
- Atlassian stays outside Keycloak OBO: the gateway holds one read-only service token for it
  (ADR 0019), so every caller acts as that account → illustrates the "token broker" problem.

**Platform identities (Kubernetes).** `lab-deployer` (cluster-admin, the Deploy workflow, until
#146), `lab-inspector` (`view`, no Secrets) and `lab-smoke` (#142, the verify agent; rights in
`infra/k3s/manifests/lab-smoke.yaml`). RBAC can't limit fields, so four ValidatingAdmissionPolicies
narrow `lab-smoke` further:

- `lab-smoke-probes`: namespace `lab-smoke` is PSA `privileged` for the node-side probes, but
  admits only `hostNetwork` pods with no privilege, host paths, Secrets, tokens or ports.
- `lab-smoke-pods`, `lab-smoke-exec`: its pods run as the `default` ServiceAccount without Secret
  volumes, and it may exec only into `smoke-*` probes (app pods in `identity`, `agents`), so it
  can't borrow a controller's token.
- `lab-smoke-writes`: on Flux objects it may only set `reconcile.fluxcd.io/requestedAt` (a spec
  patch would make the cluster-admin reconciler apply anything); Certificates only as dry runs.

Known limit: a pod it starts in a lab namespace could mount that namespace's Secrets, so "no
Secrets" stops direct reads, not reads through a pod (the keycloak smoke's probes get env vars).

```mermaid
flowchart LR
  req["Request + user JWT"] --> l1{"Level 1<br/>tool visible?<br/>CEL on jwt + tool name"}
  l1 -- "no" --> hidden["tool not listed"]
  l1 -- "yes" --> l2{"Level 2<br/>call allowed?<br/>CEL per call_tool"}
  l2 -- "no" --> deny["403"]
  l2 -- "yes" --> tx["token exchange<br/>audience = server"]
  tx --> l3["Level 3<br/>server filters data<br/>by token subject"]
```

## 7. Resource budget (VM, 8 GB) — estimates, measure with `kubectl top`

| Component | Approx. RAM |
|---|---|
| OS + k3s | 1–1.5 GB |
| agentgateway | 0.45 GB limits (controller 64/192Mi, proxy 64/256Mi requests/limits; idle ~40Mi on k3d) |
| Keycloak (+ Postgres) | 1.28 GB limits (Keycloak 512Mi/1Gi, Postgres 64/256Mi requests/limits; frontend-URL Job 16/32Mi while it runs, once per spec; ~556Mi and ~26Mi on k3d after start, measure on the VM) (3b) |
| public-gateway proxy | 0.25 GB limits (64/256Mi requests/limits, like `lab-gateway`); a challenge adds a solver pod (32/64Mi) for seconds (3b) |
| Flux | 1 GB limits (source 64/256Mi, kustomize 96/384Mi, helm 64/384Mi requests/limits; ~140Mi used on k3d with the three #138 components (helm 54Mi, kustomize 63Mi, source 23Mi); ~122Mi after #139 adds three more (helm 30Mi, kustomize 69Mi, source 23Mi; no drift-correction upgrades seen); helm-controller renders the charts and runs a drift check every 10m, re-measure on the VM) (4b) |
| cert-manager | 0.32 GB limits (controller 64/128Mi, cainjector 48/128Mi, webhook 32/64Mi; startupapicheck Job 32/64Mi at install) (3b) |
| oauth2-proxy | 0.06 GB limits (32/64Mi requests/limits; ~6Mi idle on k3d, measure on the VM) (3b) |
| Open WebUI + SearXNG | 0.9 GB limits (Open WebUI 384/640Mi, SearXNG 160/256Mi requests/limits; ~300Mi and ~112Mi in Docker, measure on the VM) (3b) |
| agentregistry (+ shared Postgres) | 0.3–0.6 GB |
| rovo-mcp | 0 (config on `lab-gateway`; e2e adds a Rovo stand-in, 16/32Mi) |
| OTel collector | 0.13 GB limits (64/128Mi requests/limits; idle ~25Mi on k3d, ~33Mi with the gateway scrape). e2e adds a Jaeger stand-in, 32/96Mi |
| contoso-hr MCP | 0.1 GB |
| kagent (Phase 8) | 0.5–1 GB |
| Headroom | ≥ 1.5 GB (tight from Phase 7: the Flux limits take 1 GB; re-measure with `kubectl top` before agentregistry and kagent) |

Rules: limits on every pod; one shared Postgres where possible (Keycloak keeps its own in
`identity`, #79); kagent only from Phase 8.

**Namespace quotas** (`infra/k3s`, ADR 0011). `requests.memory` = `limits.memory`, 20 pods each:

| Namespace | Memory quota | For |
|---|---|---|
| platform | 1.5Gi | agentgateway (lab-gateway, public-gateway + HTTP-01 solver pods), agentregistry, shared Postgres |
| identity | 1.5Gi | Keycloak + Postgres (1280Mi limits; Recreate rollouts, so never two Keycloaks) |
| agents | 1.5Gi | Open WebUI + SearXNG (896Mi limits), oauth2-proxy (64Mi), kagent (8) |
| tools | 512Mi | contoso-hr MCP |
| observability | 512Mi | OTel collector |
| cert-manager | 768Mi | cert-manager (320Mi limits + the install Job; rolling upgrades need room for a second pod) |
| flux-system | 1.5Gi | Flux controllers (1Gi limits; rolling upgrades need room for a second pod) |
| lab-smoke | 256Mi, 10 pods | smoke probes only (#142), while a smoke runs: defaults 10m/16Mi, 200m/64Mi |

The quotas add up to 8Gi. That is a ceiling per namespace, not a reservation, so
sizing each component is the real cap. A quota is raised in the PR that adds or grows a component, together
with this table and `kubectl top` numbers. Container defaults: 50m/64Mi requested,
500m/256Mi limit, at most 2Gi memory.

## 8. Data policy
- **Fake data only** ("Contoso Iberia": HR policies, IT runbooks, Finance space, VPN tickets,
  mixed Spanish/English). Free model tiers may use prompts to improve products.
- Secrets: `.env` locally (gitignored), Kubernetes Secrets on the VM. Never in Git.

## 9. Versions (fill in as we pin them)

| Component | Version | Pinned in phase |
|---|---|---|
| k3s | v1.36.5+k3s1 (installed by `deploy/bootstrap-vm.sh`; same image in e2e) | 1 |
| agentgateway | chart + images v1.7.0 (`oci://cr.agentgateway.dev/charts/agentgateway`, `cr.agentgateway.dev/{controller,agentgateway}:v1.7.0`); carries the #65 Gemini tool-schema workaround (drop on upgrade if `ALLOWED_SCHEMA_FIELDS` is fixed) and the #130 trailing-assistant one | 2 |
| agentgateway-crds | chart v1.7.0 (`oci://cr.agentgateway.dev/charts/agentgateway-crds`) | 2 |
| Gateway API | v1.6.3 standard channel (vendored in `platform/agentgateway-crds`) | 2 |
| Provider models | Groq `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`; Gemini `gemini-3.6-flash`, `gemini-3.5-flash-lite`; OpenRouter `google/gemma-4-31b-it:free` (`platform/agentgateway/manifests/models.yaml`) | 2 |
| Test images (e2e/smoke only) | `busybox:1.37`, `curlimages/curl:8.22.0`, `nginxinc/nginx-unprivileged:1.30.6-alpine` (agentgateway `llm-mock`, rovo-mcp stand-in), `nginxinc/nginx-unprivileged:1.29-alpine` (`infra/k3s` smoke), `jaegertracing/jaeger:2.23.0` (observability trace stand-in) | 1, 2, 3 |
| OpenCode | 1.19.5 (`clients/opencode/VERSION`, read by `lab setup` and `lab doctor`) | 0 |
| OTel collector | chart `opentelemetry-collector` 0.178.2 (`oci://ghcr.io/open-telemetry/opentelemetry-helm-charts/opentelemetry-collector` since #139, same chart as the HTTP repo), image `otel/opentelemetry-collector-k8s:0.163.2` | 3 |
| Keycloak | `quay.io/keycloak/keycloak:26.8.2@sha256:723b1d6e254c0fc96d5cffec860c7e0744d6a3277822b865bb538cf891575e41`; its Postgres `postgres:18.6-alpine3.24@sha256:9ba53c7d41ea093baf5c1ba635ba5434c4f979880527d49bb7d9237d3193085b`; master frontend-URL Job `curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777` (#140) | 3b, 4b |
| cert-manager | chart + images v1.21.3 (`oci://quay.io/jetstack/charts/cert-manager`, `quay.io/jetstack/cert-manager-{controller,cainjector,webhook,startupapicheck,acmesolver}:v1.21.3`); e2e ACME stand-in `ghcr.io/letsencrypt/pebble:2.10.2@sha256:ef457163cc618d6a7ab44914b01127dc2800b7257a28dadbc6ddc1aa6ecdfbfb` | 3b |
| oauth2-proxy | `quay.io/oauth2-proxy/oauth2-proxy:v7.15.6@sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048` | 3b |
| Open WebUI | `ghcr.io/open-webui/open-webui:v0.13.3-slim@sha256:8faf917243afee55e042b10ddc08ed6ae6fa9c62522c7e14d81e7cf2922325ae` | 3b |
| SearXNG | `searxng/searxng:2026.11.9-57ff753ad@sha256:287af61f1a13e86d02974fcde91a3413a9945788de38b61ffbc491d81a19bcc2` (rolling release, date tag) | 3b |
| Atlassian Rovo MCP | endpoint `https://mcp.atlassian.com/v2/mcp` (StreamableHTTP, API-token Basic auth, the path Atlassian documents for API tokens; #111 step 6 confirmed it on the VM; `platform/rovo-mcp/manifests/mcp.yaml`). Allowlisted tool names (#115): `searchJiraIssuesUsingJql`, `getJiraIssue`, `getJiraCurrentUser`, `searchConfluence`, `getConfluenceContent`, `listConfluenceSpaces` | 4 |
| Flux | v2.10.0: `ghcr.io/fluxcd/source-controller:v1.10.1`, `kustomize-controller:v1.10.1`, `helm-controller:v1.7.1` (`platform/flux/manifests/gotk-components.yaml`); e2e registry `registry:3.0.0` | 4b |
| agentregistry | TBD | 7 |
| kagent | TBD | 8 |

### Laptop toolchain (WSL2, Ubuntu 26.04)

`.wslconfig`: `memory=6GB`, `processors=6`, `swap=2GB`; `/etc/wsl.conf`: `appendWindowsPath=false`.

| Tool | Version | How installed / pinned |
|---|---|---|
| git | 2.53.0 | Ubuntu apt (security patches) |
| nvm | v0.40.8 | install script, tag-pinned |
| Node | v26.13.0 (LTS) | `nvm alias default` |
| opencode | 1.19.5 | `npm i -g opencode-ai@1.19.5` (`lab setup` checks it) |
| python3 | ≥ 3.10 (Ubuntu apt) | runs `lab` and the fake-data loader; standard library only |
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
| kubeconform | v0.7.0 |
| gitleaks | 8.28.0 |
| shellcheck | v0.11.0 |
| flux | v2.10.0 (also regenerates and checks `platform/flux/manifests`) |
| PyYAML (policy.py) | 6.0.3 |
| mermaid-cli (diagram check) | 11.4.2 |

## 10. Open questions
- Does the Atlassian Rovo MCP server work on the Free plan with a scoped API token? (Sources
  disagree; #111 step 6 answers it.)
- Do Atlassian Free plans support space-level restrictions for permission tests?
- Which agentgateway features used here are open source vs Enterprise (e.g., gateway-issued OBO with `act` claim)?
- Does OpenCode emit useful OTel traces itself, or do we rely on gateway traces? Its web
  searches (and Open WebUI's) go straight to the search engine and are not traced at the gateway
  (until search is an MCP tool, P6).
- How does laptop OpenCode send a Keycloak token on model calls? 1.19.5 sends a static key to
  custom providers; likely a local token proxy in the harness (#21, ADR 0017).
- Best way to sync catalog → OpenCode config (`arctl configure` doesn't list OpenCode).
- Keycloak RAM footprint on the VM: acceptable, or run it in dev mode with an embedded DB?
- **Control-plane API + UI** (after Phase 9): self-service API/UI to create and manage hub
  elements (agents, tools, aliases, policies). Not yet a phase — scope it when Phase 9 closes.

## 11. Decisions
See `docs/adr/`. Current: 0001–0021.
