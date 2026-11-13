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

## Phase 2 — Model gateway (2026-11-09)
> Draft by Claude from the PRs and our chats. Edit it into your own words.

- **What I built:** agentgateway v1.7.0 in Kubernetes mode (controller + `lab-gateway`, #10).
  - **Aliases:** `coder`, `fast` and `judge` as public virtual models over `Internal` provider
    models (#50). Only the gateway has egress, to public :443.
  - **Failover:** each alias is a failover chain across Groq, Gemini and OpenRouter `:free`, with
    a 30 s eviction on 429/5xx and a retry on the listener, so a rate limit is invisible (#11).
  - **Laptop access:** a loopback-only NodePort reached through an SSH tunnel (#51, #52).
    OpenCode on my laptop now talks to one endpoint and holds no provider keys (#12).
  - **Two provider quirks fixed at the gateway:** Gemini tool schemas (#65) and Groq
    `reasoning_content` (#67), ADR 0013. Plus a firewall bootstrap that fails closed (#59).
- **What I learned:**
  - The gateway is a control point, not just a router. Aliases decouple clients from vendors,
    keys live only there, and one place absorbs every vendor's API differences.
  - Failover needs three parts: eviction, so the next requests skip a bad provider; retry, so the
    request that failed still succeeds; and a strict test double that returns 429 on demand.
  - NodePorts bypass ufw: kube-proxy rewrites the traffic before the firewall sees it. Binding
    them to loopback (`nodeport-addresses`) is the real control. A NetworkPolicy can't stop a
    node talking to its own pods.
  - "Curl works" isn't "the client works". OpenCode's real requests (tools, multi-turn
    reasoning, big prompts) found two bugs that no smoke check had.
- **What surprised me / broke:**
  - **agentgateway's code and docs disagree:** `Retry-After` is ignored when an eviction
    duration is set, retry replays only bodies ≤ 64 KiB, Gemini tool schemas keep fields Gemini
    rejects, and Groq gets `reasoning_content` back. Reading the pinned source answered what the
    docs couldn't.
  - **Provider churn:** Groq shut down both Llama models in August. The reviewer caught them as
    middle tiers before they reached the VM. Free tiers are a moving target.
  - **Firewall:** re-running the bootstrap restarted k3s, ufw failed mid-reload, and the
    firewall stayed off for about 10 minutes. The script now fails closed (#59).
  - **IPv6:** the VM has a public IPv6 too. A smoke check that assumed one IP failed the first
    deploy, so both are now tested.
  - **Tokens:** Groq's free 8K tokens per minute can't fit OpenCode's prompt, so `coder`
    (Gemini) is the one to use in OpenCode.
- **Enterprise takeaway (for the hub):** this is the APIM AI Gateway layer. Publish aliases, not
  vendor models. Pool capacity with failover and circuit breakers. Keep credentials and egress at
  the gateway only. Normalize vendor quirks in per-backend policies, so every spoke gets the fix
  once. Every workaround carries its removal condition, and every upgrade re-tests them.
- **Open questions:**
  - Should a request that's too large for Groq's per-minute token limit (413) fail over too, or
    is "use `coder` for OpenCode" enough?
  - Narrow the listener-wide retry before MCP tools share it in Phase 6 (#63).
  - Re-check the workarounds (#65, #67) on the next agentgateway release.

## Phase 3 — Observability (2026-11-10)
> Draft by Claude from the PRs and our chats. Edit it into your own words.

- **What I built:** an OTel collector in `observability` exporting traces and metrics to
  Grafana Cloud free (EU), with a write-only token (#70, #13).
  - **Policy first:** metadata only, no prompt or response text (ADR 0014, #15).
  - **Traces:** every gateway request, 100% sampled, as a span with alias, provider model,
    tokens, cost and duration (#14). A failover shows up as a 429 child, then a 200 child.
  - **Metrics:** the collector scrapes the gateway's Prometheus endpoint every 30 s, with drop
    rules that keep it at ~350 of 582 series (#71).
  - **Verified end to end:** one real OpenCode request is visible as a trace in Grafana (#72).
- **What I learned:**
  - One collector in front of the vendor: producers speak OTLP to one in-cluster endpoint, and
    only the collector holds the Grafana token and has egress. Changing backends is one change.
  - "No prompt text" has to be tested, not assumed: the smoke check puts a random canary in the
    prompt and the reply and proves it appears in no attribute of a trace it did find.
  - The alias and the provider model live on different fields: `agw.ai.original_model` (alias)
    vs `gen_ai.request.model` (provider model after failover); `backend` on HTTP metrics vs
    `gen_ai_request_model` on token metrics. Tokens per alias need a label (Phase 5).
  - Cardinality is a budget from day one: drop whole histograms you won't use, keep `_sum` and
    `_count`, and let smoke fail above 1000 series.
- **What surprised me / broke:**
  - **Silent failure:** without a ReferenceGrant the gateway sends no spans while its policy
    still says `Accepted=True`. And v1.7.0 only enforces grants for policies in a non-default
    mode, although the CRD says they're required (ADR 0015). Check the effect, not the status.
  - **Spec drift again:** `gen_ai.request.model` holds the provider model, not the alias the OTel
    GenAI convention suggests. Reading the pinned source settled it.
  - **Key leak risk in spans:** upstream `http.path` is recorded; safe here because keys travel
    in headers, but a `?key=` provider would leak it. Smoke now checks the fake key never shows.
- **Enterprise takeaway (for the hub):** this is the App Insights / Azure Monitor layer of the AI
  gateway. Trace every model call at the hub, whatever the client, with GenAI attributes and no
  content by default (GDPR, EU AI Act logging). Put a collector between producers and the
  vendor, budget cardinality, and make cross-team wiring opt-in by the target's owner.
- **Open questions:**
  - Does OpenCode emit useful traces itself, or are gateway spans enough (`architecture.md` §10)?
  - Who sent the request: user identity on spans and metrics waits for Phase 5 (ADR 0014).
  - Dashboards and alerts (token budget, error rate per alias) were out of scope; worth a task?
**Lesson link:** "measure at the control point, store metadata, not content".

## Phase 4 — Tools and fake knowledge (2026-11-13)
> Draft by Claude from the PRs and our chats. Edit it into your own words.

- **What I built:** a read-only info agent over fake Jira/Confluence, its tools behind the gateway.
  - **Fake data:** "Contoso Iberia" fixtures in Git and a loader (#112, #113), seeded with a
    write token that expired after one day (#117).
  - **Tools:** Atlassian's remote Rovo MCP behind `lab-gateway` at `/mcp`. The gateway injects a
    read-only scoped token, so the laptop holds nothing (ADR 0019, #114). A CEL allowlist on the
    tool name lets only read tools through (#115). The gateway sets the site's `cloudId` on every
    call (ADR 0020, #128, #129).
  - **Agent:** `jira-scout` in the catalog, linked into OpenCode by `lab setup` (#116, #18), with
    a 10-question golden set and runner (#19).
  - **Verified end to end:** OpenCode with jira-scout answered the owner's questions, refused to
    create a ticket, scored 10/10, and its MCP calls appear in Grafana without arguments (#118).
- **What I learned:**
  - Read-only is a stack, not a flag: gateway allowlist (the control), token scopes, admin
    toggles, the agent file. Only the first one is in our hands at runtime.
  - A connector has two kinds of config: the credential (Secret) and the tenant (`cloudId`,
    ConfigMap). Neither belongs in an agent prompt or a golden set.
  - The gateway is where provider quirks get absorbed: a tenant id written into arguments, and a
    trailing assistant message re-sent as `user` for Gemini (#130). Clients stay unchanged.
- **What surprised me / broke:**
  - **First verify failed twice over:** the token lacked scopes, and the agent didn't know which
    Atlassian site to use. Both looked like "the agent is bad" until we read the actual errors.
  - **Step limit vs provider rules:** OpenCode 1.19.5 ends its last step with an assistant
    message, which Gemini rejects. The user saw a provider error instead of a summary (#130).
    Found by reading OpenCode's source, not its docs.
  - **CEL limits:** v1.7.0's CEL has no list slicing, so "the last message" is matched by value.
    Good enough, but it's the kind of corner a newer version may make cleaner.
- **Enterprise takeaway (for the hub):** connectors are platform-held service credentials, least
  privilege, behind one MCP gateway that enforces the tool allowlist and binds the tenant (APIM
  named values + policy). Makers pick a "connection", never a token or a site id. A shared
  service identity is the honest interim until per-user OBO (Phases 5–6).
- **Open questions:**
  - Every call acts as the owner's account: what does "my tickets" mean once Phase 5 brings users?
  - The Rovo tool names are a contract the allowlist depends on: how do we notice when Atlassian
    renames or adds tools?
  - Should the golden-set runner become a CI gate on agent and gateway changes (#35)?
**Lesson link:** "the gateway holds credentials, tenant and policy; agents hold none of them".
