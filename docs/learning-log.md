# Learning log

One entry per phase (or per meaningful task). Keep it short.

## Template
### Phase N — Title (YYYY-MM-DD)
- **What I built:**
- **What I learned:**
- **What surprised me / broke:**
- **Enterprise takeaway (for the hub):**
- **Open questions:**

---

## Phase 0 — Foundations
### Task 4 — The architecture in my own words (2026-11-01)
- **Hub and spoke:** the hub (platform) owns the critical, global parts — authentication,
  which models are available, permissions — and adds the guardrails, hiding that complexity
  from end users. Spokes (business units) build the agents, workflows and data sets they
  need on top of the hub, so the platform team isn't a bottleneck.
- **Building blocks:** an LLM gateway for model access, a registry for agents, role-based
  controls, and later a control-plane API (+ UI) to create and manage hub elements.
  OpenCode for conversational/dev work; kagent for unattended agents.
- **Gaps found in review:**
  - agentgateway is the front door for **tools (MCP)** too, not only models.
  - Authorization has 3 levels: tool visibility, per-call check (gateway), data filter (MCP
    server). Identity always comes from the **token**, never from the agent.
  - **Token exchange / OBO**: the gateway swaps my token for a narrower one scoped to one
    server → the agent acts as me, with no more rights than me.
  - **Observability + evals** are hub services: they prove the guardrails work (AI Act).
  - The registry is a **catalog** (MCP servers, skills, prompts, agents + owner, tier,
    data class) = the AI inventory.
- **Flow D (unattended agent):** kagent uses its own agent identity with access only to
  what it needs. *Review:* also gives accountability — traces show the agent, not me — and
  it keeps working when I'm offline without borrowing my (broader) rights.
- **Flow C (Marta asks for salary bands):** the MCP server stops her if OBO is done right
  and it gets her identity; the gateway can also block it via CEL. *Review:* in our design
  it's **both, always** (defense in depth): the gateway hides the tool and blocks the call;
  the server filters data as the last line, in case the gateway is misconfigured or bypassed.

### Task 2 — Repo, issues and board (2026-11-01)
- **What I built:** private repo `xmunozdev/ai-platform-lab` (SSH remote); 10 milestones,
  8 labels, 37 issues from `scripts/create-github-issues.sh`; Projects board "AI Platform Lab"
  linked to the repo, closed issues auto-move to Done.
- **What I learned:**
  - SSH key (git push/pull) and `gh` token (GitHub API) are two separate credentials;
    `gh auth login` can set up both. One key per purpose → revoke one without breaking others.
  - The `project` token scope is needed for board commands; it's not in the default login.
  - The first commit can't go through a PR: a PR needs an existing base branch.
- **What surprised me / broke:** Nothing at all on this phase
- **Enterprise takeaway (for the hub):** PRs are the change-approval gate (L5), but on a
  private repo with GitHub Free, branch protection/rulesets aren't enforced — "PR-only" is a
  convention, not a control. A gate you can bypass is a workflow, not infrastructure.
- **Open questions:** do we upgrade/make public later to enforce the gate for Phase 9 evals?

### Workflow change — autonomous build, SSH deploy, throwaway k3s (2026-11-07)
- **What changed:** Claude now builds `ready` issues end to end, like habit-quest (ADRs 0007–0009).
  I learn by reading each PR's "Why / enterprise mapping" and the phase entries here.
- **What I learned:** a k3s cluster in Docker (k3d) starts in seconds, so every change can be
  proven on a real cluster before merge. **cgroups** are the kernel feature that enforces pod
  CPU/memory limits; Kubernetes ≥ 1.35 refuses the old cgroup v1 by default.
- **What surprised me / broke:** Claude's cloud sandbox needed three workarounds (cgroup v1, its
  HTTPS proxy CA, `oom_score_adj`); none apply to the VM or GitHub runners.
- **Enterprise takeaway:** ephemeral environments per change + stand-ins for SaaS dependencies;
  humans own intent and risky changes, automation owns the routine path.

## Phase 1 — Cluster (2026-11-08)
- **What I built:** k3s on the VM (pinned, bootstrap script), push deploys over SSH with
  rollback (#43), five lab namespaces with Pod Security `baseline`, default requests/limits and
  memory quotas (#47, ADR 0011), and default-deny NetworkPolicies with DNS only (#48). Every
  change is proven on a throwaway k3d cluster before merge, and the deploy runs the same smoke
  checks on the VM. `kubectl` stays on the VM over SSH, read-only by default (#7 skipped).
- **What I learned:**
  - Quotas, LimitRanges, Pod Security and NetworkPolicies are all enforced by the API server or
    the node, not by a pipeline: a workload can't opt out.
  - NetworkPolicies are allow-lists that add up; once one selects a pod, everything else is
    denied, including same-namespace traffic. Cross-namespace traffic needs egress on the client
    and ingress on the server.
  - Server-side apply tracks a field manager per writer; two writers sharing one can delete
    each other's fields (the e2e fixture almost dropped the Pod Security labels).
- **What surprised me / broke:** a brand-new pod is unfiltered for a moment: k3s's policy
  controller programs it shortly after it starts, and a fresh pod reached the internet through
  `default-deny`. Smoke checks now probe from pods that have run for a few seconds. GitHub
  downloads were flaky enough to need retries in the bootstrap (#46).
- **Enterprise takeaway (for the hub):** this is the landing zone a hub gives each spoke:
  quotas, a security baseline and zero-trust networking that tenants inherit. A prompt-injected
  agent can only reach what a reviewed policy allows, and policy controllers have a startup
  window that defense in depth must cover.
- **Open questions:** egress to SaaS (model APIs) needs `ipBlock`, since policies can't match
  hostnames. Do we route all of it through agentgateway in Phase 2 and allow egress only there?
