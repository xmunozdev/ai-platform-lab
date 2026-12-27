# Learning log

One short entry per closed phase: what I learned and the enterprise takeaway.

## Phase 0 — Foundations (2026-11-01)
- **Hub and spoke:** the hub owns the global parts (authentication, available models,
  permissions, guardrails); spokes build agents and data sets on top, so the platform team
  isn't a bottleneck.
- agentgateway is the front door for tools (MCP) too. Identity always comes from the token.
  Three authorization levels: tool visibility, per-call check (gateway), data filter (server).
- OBO: the gateway swaps my token for a narrower one scoped to one server. Unattended agents use
  their own identity, so traces show the agent and it never borrows my rights.
- Defense in depth: the gateway hides and blocks, the server still filters.
- On GitHub Free private repos, branch protection isn't enforced: a gate you can bypass is a
  workflow, not a control.

## Phase 1 — Cluster (2026-11-08)
- Quotas, LimitRanges, Pod Security and NetworkPolicies are enforced by the API server/node:
  workloads can't opt out. Policies are additive allow-lists; cross-namespace needs both sides.
- A new pod is unfiltered for a moment before the policy controller programs it.
- Server-side apply field managers: two writers sharing one can delete each other's fields.
- **Takeaway:** this is the landing zone each spoke inherits; zero-trust networking limits what
  a prompt-injected agent can reach.

## Phase 2 — Model gateway (2026-11-09)
- Aliases decouple clients from vendors; keys and egress live only at the gateway.
- Failover = eviction + retry + a test double that returns 429 on demand.
- NodePorts bypass ufw; binding them to loopback is the real control.
- agentgateway's code and docs disagree (`Retry-After`, 64 KiB replay, Gemini schemas, Groq
  `reasoning_content`): read the pinned source. "Curl works" isn't "the client works".
- **Takeaway:** publish aliases, pool capacity with failover, normalize vendor quirks once at
  the gateway, and give every workaround a removal condition.

## Phase 3 — Observability (2026-11-10)
- One collector in front of the vendor: producers speak OTLP, only it holds the token.
- "No prompt text" must be tested (canary in prompt and reply), not assumed.
- Missing ReferenceGrant = no spans while the policy still says Accepted: check effects, not status.
- Budget cardinality from day one.
- **Takeaway:** trace every model call at the hub with GenAI attributes and no content by
  default (GDPR, AI Act logging).

## Phase 4 — Tools and fake knowledge (2026-11-13)
- Read-only is a stack (gateway allowlist, token scopes, agent file); only the gateway is a
  runtime control.
- A connector has a credential (Secret) and a tenant (`cloudId`); neither belongs in a prompt.
- The first verify failed on token scopes and a missing site: read the real errors before
  blaming the agent. OpenCode's max-steps message broke Gemini (found in OpenCode's source).
- **Takeaway:** connectors are platform-held, least-privilege service credentials behind one
  MCP gateway that enforces the allowlist and binds the tenant. Shared identity is the honest
  interim until per-user OBO.

## Phase 5 — Identity (2026-12-12)
- The gateway validates JWTs offline against Keycloak's JWKS: no JWKS → fail closed; revocation
  and key rotation lag up to 5 minutes. Offline validation trades instant revocation for speed.
- Both touchpoints (OpenCode and the web chat) act as the user, so one `sub` carries one budget
  and one trace everywhere; a shared chat credential would have hidden who did what.
- A public admin console is protected by its login (password, TOTP, lockout), not the network;
  a lockout can be used to lock the owner out for a while, so a break-glass account matters.
- **Takeaway:** identity is the user's token end to end, like Entra tokens through APIM; every
  shortcut (shared keys, a forwarded token) loses the user or widens the blast radius.

## Phase 6 — MCP gateway (2026-12-05)
- Three authorization levels, each tested with a denial: the gateway hides and blocks tools by
  role (CEL), token exchange narrows the token to one server, the server filters by subject.
- The chat calls `/mcp` as the signed-in user: per-user traces come free, and an ended session
  must stop tool calls (it does, within the token's refresh window).
- Web search as a gateway tool: one egress path, traced per user, results labelled untrusted;
  `web_fetch` refuses private addresses and redirects into the cluster (SSRF).
- Counting gateway spans miscounts tool calls when the gateway retries: count at the client.
- Live web evals drift; stand-in pages (a public gist) keep the disagreement and injection
  cases deterministic.
- **Takeaway:** tools sit behind the same front door as models, with the user's identity carried
  end to end and enforced at the gateway and again at the server.

## Phase 7 — Catalog (2026-12-16)
- The catalog is code: one reviewed PR per tool change generates gateway targets, role rules and
  agent tool lists, and `check.sh` fails on a stale generated file. A registry product wasn't
  needed until it could feed the gateway.
- A hosted agent keeps the user through two token exchanges (two-hop OBO); forwarding the user's
  gateway token would let any holder replay it with another prompt.
- A chat's own instructions are preferences, never rules: only tools, roles and budgets hold
  whatever the text says.
- **Takeaway:** like API Center/APIOps: the inventory, the policy and the agent definitions come
  from one source, so they can't disagree.

## Phase 8 — Autonomous agent (2026-12-07)
- An unattended agent has its own client and role (client credentials), like a service principal
  with an app role: traces name the agent, and it never borrows a person's rights.
- kagent 0.10.x has no A2A auth, so the NetworkPolicy is the boundary; a per-`sub` budget and a
  step cap stop a runaway loop.
- **Takeaway:** human-on-the-loop needs identity, budget and a step cap, not just a prompt.

## Phase 9 — Evals and governance (2026-12-16)
- First AI inventory review: every agent kept its purpose, risk and oversight. Reading HR data
  by role isn't an employment decision, so the assistant is limited risk, not high; the
  unattended agent is human-on-the-loop (traces, budget, step cap), not in the loop. The review
  date expires after 180 days and `check.sh` enforces the next one.
- Judge calibration (2026-12-16): 27/30 (90%, target 85%) against my labels on 30 real answers,
  10 of them made subtly wrong; gpt-oss-120b 18/20, qwen3.8-27b 9/10. It caught every planted
  error. Misses: it fails extra facts not in the reference, a cited injected page even when the
  answer ignored it, and with no reference it trusts its own outdated knowledge ("Python 3.15
  doesn't exist"). Free tiers limit tokens per minute, so the judge waits and retries on 429.
- **Takeaway:** an LLM judge is a model too: measure it against human labels before it gates
  anything, and per answering model, because the alias fails over.

## Phase 10 — Hub portal (2026-12-15)
- The portal changes the platform only by opening PRs: slower than a button, but every change is
  reviewed, checked and applied by Flux. Its GitHub write credential is the thing to guard.
- Forms validate with the same code as `check.sh`, so a form can't open a PR CI would refuse.
- **Takeaway:** an internal developer portal is a front end to GitOps, not a second control plane.

## Phase 11 — Coding agent (2026-12-16)
- Hosted agents share one runtime, each with its own client: a new agent costs one small pod.
- The coding agent writes as the user and only through PRs from `coder/` branches, never merges;
  branch protection on the default branch stays the repo owner's job.
- **Takeaway:** let an agent propose, and keep the merge with a person.

## Phase 11a — Composable agents (2026-12-17)
- An agent lists its tools, skills and agents; servers don't list their agents, so adding a tool
  to one agent touches one line.
- Agents sign in with their pod's service-account token (federated client authentication): no
  Secret per agent, but a read token works until it expires.
- One agent asking another widens what an injected page can reach; the user's role and the
  `coder/` branch rule still bound it.
- **Takeaway:** like Entra workload identity federation: no stored secrets, short-lived tokens.

## Phase 11b — Design tool (Penpot) (2026-12-18)
- A SaaS without user OAuth gets one service identity, pinned to one team over fake data; the
  gateway's trace still names the user even when the SaaS audit shows one account.
- **Takeaway:** when the vendor can't do OBO, narrow the service identity and audit at the gateway.

## Phase 12 — Audit trail (2026-12-15)
- The audit trail is the gateway's access log: no new pod, one record per call. Calls that skip the
  gateway leave none, so NetworkPolicies must keep it the only path.
- **Takeaway:** one choke point gives audit for free; any bypass is an audit gap.

## Phase 13 — Guardrails (2026-12-17)
- Block high-risk data (cards, IBANs, DNI/NIE), mask the rest, withhold injected tool results so
  the run goes on. The webhook fails closed, so it sits on every model call's path.
- Pattern rules miss paraphrased injections; prompts stay the second defence.
- **Takeaway:** like Prompt Shields and PII detection behind APIM: guardrails are a gateway
  policy, measured by what they let through and what they wrongly stop.

## Phase 13b — Workflows (2026-12-19)
- Workflows are code run by one small runner; each step goes through the gateway's role rules,
  budget and audit like any other call.
- Workflows act as people (the requester, then the approver); only timers and webhooks use the
  runner's identity, so a new workflow never changes the realm.
- GitOps can't always change a live object's shape: Flux's dry-run refused switching the runner's
  Deployment to `Recreate`, so a pod with a volume claim rolls with no surge instead.
- **Takeaway:** like Copilot Studio agent flows: approvals are an identity hand-off, not a flag.

## Phase 13c — Platform roles (2026-12-26)
- The IdP says who is in which group; Git says what a group may do. A new role is a reviewed PR and
  never an IdP change, but a group's name becomes a contract between the two.
- Coarse access (which tool) belongs at the gateway, row access (whose data) in the system of record:
  only HR knows who reports to whom.
- One role file decides many things, so an edit can widen access far from where it is made: evaluate the
  generated rules for every role and tool, and keep the groups that may hold confidential tools in a test.
- **Takeaway:** like Entra groups mapped to app roles: group membership in the IdP, permissions in code.

## Phase 13f — Visual workflow builder (2026-12-27)
- Slots beat free arrows: a canvas that only offers valid places has fewer errors to explain, and it
  still writes the same file a person would.
- The first real use found what the tests couldn't: a form is useless without the values it expects, and
  an approval nobody can find in the interface isn't usable. Try it as the user before calling it done.
- A second door to a decision needs the first one's rules: agents were barred from approving over MCP,
  and the chat model needed the same bar at the gateway.
- **Takeaway:** like Copilot Studio's designer with approvals in Teams: the designer writes reviewed code,
  and people decide where they already work.

## Phase 13g — Public demo (2026-12-25)
- The demo runs the real rules: contoso-hr's own filter over the fake data and the catalog's roles
  give each person's answer, so a role change makes the page stale and the check red.
- A strict page (no script) can still be animated and interactive: radio buttons and CSS are enough,
  and "reduce motion" shows every step at once.
- **Takeaway:** generate the product tour from the access rules, or it soon shows a product nobody has.

## Phase 13h — Delivery hardening (2026-12-23)
- A gate proves only what it checks: a label shows that someone with write access set it, not that a
  person approved.
- Test pure logic (role rules, network flows) in seconds and keep the cluster for boundaries: the
  nightly got twice as fast and failures point at one cause.
- A random red is a bug with a cause: `kubectl exec -i` can lose its input and still exit 0, and Flux
  restarts what a test stopped.
- Rule of Two: decide per run what an agent may still do from what it has read, not from its prompt.
- **Takeaway:** protect the delivery path like production: whoever can change the pipeline or the
  permissions can change everything behind them.
