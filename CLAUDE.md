# AI Platform Lab

A personal **AI platform lab**: a small-scale enterprise hub-and-spoke AI platform (model
gateway, identity + OBO, MCP gateway, catalog, agent runtimes, observability, governance) on a
single k3s VM. The owner builds an enterprise AI platform at work (Microsoft shop, Entra ID,
Spain → GDPR + EU AI Act) and uses this lab to understand every layer. Everything in English.

Architecture: `docs/architecture.md`. Scope and order: `docs/phases.md` (phase = milestone,
task = issue). Decisions: `docs/adr/`. How we work: ADRs 0007–0009.

## Golden rules

1. **Git is the only way into the cluster.** Claude never runs `kubectl apply/delete` or
   `helm install/upgrade` against the VM. Merged changes reach it through Flux, which pulls
   `main`; nothing in GitHub Actions can log in to the VM. Deployed = `vm-smoke` green on the
   merge commit (the VM verify agent: Flux Ready at it).
2. **Prove what matters before merge.** Static checks plus the throwaway k3s cluster
   (`scripts/e2e.sh`). A change ships with the few checks that prove its outcome: the happy
   path, and each security boundary it adds (a denial with a control). Don't test what Git
   already says, what an upstream product documents, or prose in docs. Nothing smoke-tests the
   VM: Flux health is the deploy signal (ADR 0022).
3. **Every pod has requests and limits** (8 GB VM). Size them from `kubectl top` on the VM.
4. **Pin everything** (k3s, charts, images, CLIs) and record it in `docs/architecture.md` →
   Versions. agentgateway, agentregistry, kagent and OpenCode change fast (several are 0.x):
   read the docs for the pinned version before writing config, and say when unsure.
5. **Fake data only, no secrets in Git.** Free model tiers may train on prompts; never connect
   real company systems. Secrets are created by the owner as Kubernetes Secrets (referenced by
   name) or GitHub secrets; never print their values.
6. **Small PRs**, one issue each, from a `claude/` branch, Conventional Commits. Never push to
   `main`.
7. **Explain for learning.** Each PR has a "Why / enterprise mapping" section (which layer in
   `docs/architecture.md` §4 it maps to), and updates the architecture diagrams it affects in
   the same PR, so `docs/architecture.md` always shows what is really deployed. When a phase's milestone closes, write its
   `docs/learning-log.md` entry and an ADR for any lasting decision.
8. When a rule here and an issue disagree, or a product behaves differently than its docs,
   stop and ask (blocked protocol); don't silently pick one.

## Layout

```
infra/k3s/        cluster-level: namespaces, LimitRanges/quotas, NetworkPolicies
platform/<name>/  one folder per platform component (agentgateway, keycloak, observability, …)
catalog/          agents, skills, MCP entries
clients/opencode/ OpenCode config template + catalog sync (laptop side)
data/fake-contoso fake Jira/Confluence data generators
evals/            golden sets, judge, CI gate
deploy/           bootstrap-vm.sh (one-time VM setup), verify.sh (VM verify agent, vm-smoke)
scripts/          check.sh, e2e.sh, render.sh, policy.py, install-tools.sh, lib/, tests/
docs/             architecture, phases, ADRs, learning log
```

Each component folder has a README: what it is, how it's installed, how it's verified,
resource limits.

## Workflow

Issue lifecycle: `idea` → `spec-review` → `ready` → `in-progress` → PR → merged → deployed
(merged changes reach the VM through Flux; done = `vm-smoke` green).
`blocked` = waiting on one question for the owner. `human-task` = only the owner can do it
(sign-ups, API keys, laptop steps, VM bootstrap); Claude writes the exact steps into the issue
and never picks it up. `needs-human` = the PR touches guarded paths (`.github/`, `.claude/`, `CLAUDE.md`, ADRs 0007/0023,
`deploy/`, `clusters/`, Flux and any component's `flux/` folder, the check tooling in `scripts/`,
any `policy-exemptions` file, `lab-smoke.yaml`, realm `lab-admin`; source of truth:
`.github/workflows/guard.yml`, ADR 0023) and
waits for the owner's `human-approved` label. Never add `human-approved` yourself. Green
`claude/` PRs (`check`, `e2e`, `guard`) are squash-merged by the Automerge workflow.

| Skill              | Use                                                                 |
| ------------------ | ------------------------------------------------------------------- |
| `/roadmap [topic]` | discuss and change `docs/phases.md` with the owner                  |
| `/spec <idea>`     | turn an idea or phase task into `ready` / `human-task` issues       |
| `/implement <n>`   | build one issue end to end, no human interaction                    |
| `/nightly [N]`     | fix own red PRs, then implement up to N (default 3) ready issues    |
| `/checkin`         | weekly status issue                                                 |
| `steward`          | how to drive a PR to green and deployed                             |
| `k8s-component`    | component contract: install.sh, smoke.sh, limits, pins, netpols     |

Subagents: `planner` (Opus, read-only plan for M issues, new components, new versions) and
`reviewer` (read-only review before every PR; Opus for M, Sonnet for S). Broad searches: the
built-in `Explore` agent. Hooks: `guard-bash.sh` blocks force/main pushes, `.env` reads, and
kubectl/helm changes or secret dumps outside a `k3d-*` context; `session-start.sh` installs the
pinned CLIs in cloud sessions (`scripts/install-tools.sh`).

## Commands

| Task                                               | Command                                     |
| -------------------------------------------------- | ------------------------------------------- |
| Install pinned CLIs                                | `scripts/install-tools.sh`                  |
| Static checks (CI job `check`)                     | `scripts/check.sh`                          |
| Throwaway k3s + install + smoke (CI job `e2e`)     | `scripts/e2e.sh <component paths>`          |
| e2e: smoke changed (dependents installed) / everything (nightly) | `scripts/e2e.sh --changed origin/main`, `--all` |
| Keep the e2e cluster to debug (`k3d-lab-e2e`)      | `E2E_KEEP=1 scripts/e2e.sh …`               |
| Retry on the kept cluster: reinstall + smoke only these (local) | `scripts/e2e.sh --reuse <component paths>` |
| Render one component without a cluster             | `scripts/render.sh <component> [vm\|e2e]`   |
| Tooling self-tests (policy, deps)                  | `scripts/tests/run.sh`                      |
| Debug the VM cluster (read-only)                   | `fix: VM smoke failed` issue; owner's tunnel |

## Environment

- VM: Linux, 4 vCPU / 8 GB, k3s single node, dedicated to this lab. Flux pulls `main`; the verify
  agent posts `vm-smoke` to GitHub. Nothing connects in from GitHub Actions; the Kubernetes API is
  reached only through the owner's SSH tunnel.
- Laptop (owner): Windows + WSL2 (Ubuntu), repo in `~/projects/ai-platform-lab`, OpenCode.
- Claude cloud sessions: Docker + k3d for the throwaway cluster (see ADR 0009 for the sandbox
  workarounds).
- SaaS: GitHub (code, issues, board, Actions), Atlassian Free (fake Jira/Confluence), free
  model APIs, Grafana Cloud free (traces).

## Conventions

- Commits/PR titles: `feat(gateway): …`, `fix(identity): …`, `docs: …`, `chore: …`, `test: …`.
- Lasting decisions get an ADR in `docs/adr/` (template `0000-template.md`, ≤ 40 lines).
- Line endings LF (`.gitattributes`). Docs concise and readable on mobile.
- **Writing:** docs state what is true now; history (which issue changed what, and why) lives
  in ADRs, PRs and Git, not in READMEs or `docs/architecture.md`. Issue and PR bodies stay under
  ~30 lines. Replies to the owner are short: the result first, no restating of what they said.
- Don't add tools or charts for what a few lines can do; justify new ones in the PR.
