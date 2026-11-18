---
name: implement
description: Implement one `ready` GitHub issue end to end without human interaction - branch, plan, config plus outcome checks, static checks and e2e on a throwaway k3s, reviewer agent, PR with auto-merge, drive CI to green, confirm deploy, close out. Use when asked to implement, build or ship a specific issue.
argument-hint: <issue-number>
disable-model-invocation: true
---

# /implement <issue>

You own issue #$ARGUMENTS from `ready` to deployed. Nobody is watching: never wait for a human
unless a step below says to use the **blocked protocol**.

GitHub access: `gh` when it exists (GitHub Actions), otherwise the GitHub MCP tools
(`mcp__github__*`). Repo: `xmunozdev/ai-platform-lab`.

## 0. Preconditions (stop and explain if any fails)

- The issue is open and labelled `ready` (or `go`), not `blocked`, `in-progress` or `human-task`.
- It has numbered acceptance criteria (AC). If not → blocked protocol.
- Every issue under "Depends on" is closed. If not → stop; do not label anything.
- No open PR already references it. If one exists, drive that PR instead (step 7).

## 1. Claim

- Labels: remove `ready`/`go`, add `in-progress`.
- `git fetch --prune origin && git switch -c claude/<n>-<short-slug> origin/main`
  (in a cloud session with a designated `claude/` branch, use that branch instead).
- Reusing a branch after its PR merged: `git fetch --prune origin && git checkout -B <branch>
  origin/main` and a plain push start it clean. Never merge the old head back in.

## 2. Understand, then plan

- Size M, a new component, or a new product/chart version: spawn the `planner` agent (Opus)
  with the issue number. If it reports a conflict → blocked protocol with its question.
- Size S that extends an existing component the same way: skip the planner; read that component
  and write the plan yourself, naming the files you copy from.
- Post the plan as ONE issue comment ("Plan"), then follow it. Continue immediately.
- Load `k8s-component` for any change under `infra/` or `platform/`.

## 3. Build, then prove

Build the config, then add the checks named in the issue's "Checks" (or ≤ 3 under the
`k8s-component` contract: happy path, plus a denial with a control per new security boundary;
ADR 0022). Keep the diff to what the issue asks (≈ ≤ 400 changed lines).
Out-of-scope ideas → a new issue labelled `idea`, not this PR.

Read the docs for the pinned version before writing config. Never weaken an AC. If an AC is
wrong, contradictory, impossible, or the product behaves differently than its docs → blocked
protocol. If the change needs a Secret, account or laptop step that doesn't exist yet → open a
`human-task` issue with exact steps, link it under "Depends on", and use a stand-in in e2e.

## 4. Verify locally

`scripts/check.sh` (static checks) and `scripts/e2e.sh <component paths>` (throwaway k3s:
installs deps + components, proves idempotency, runs every `smoke.sh`, tears down). Both green
before going further. Fix root causes; never skip checks.

## 5. Independent review

Spawn the `reviewer` agent in the **foreground** (`run_in_background: false`) with: the issue
number, its AC, and `git diff origin/main...HEAD`. Size S: pass `model: sonnet`; M keeps Opus.
Fix every **blocking** finding; apply cheap **non-blocking** ones; re-run step 4. Re-review at
most 2 more rounds; still blocking after that → blocked protocol.

## 6. Ship

- Docs in the same PR: component README, tick the task in `docs/phases.md`, ADR for lasting
  decisions, and `docs/architecture.md`: §3 components, §7 budget, §9 versions, and **every
  Mermaid diagram the change affects** (new component or edge in §2.1, switch its node from
  `planned` to live once it deploys with this PR, delivery steps in §2.2, request flows in §5,
  authorization in §6). Render-check changed diagrams (`scripts/check.sh` once it exists).
- **Phase close**: if this issue is the last open one in its milestone, add the phase's
  `docs/learning-log.md` entry (what was built, what was learned, surprises, enterprise takeaway).
- Commit with Conventional Commits (`feat(gateway): add model aliases`), body ends with
  `Closes #<n>`. Push once, with everything above in it: every push starts a full CI run.
- Open the PR with `.github/pull_request_template.md` (or its sections: What changed; Why /
  enterprise mapping; Checks (the outcome checks added, max 5, no AC table); Verification
  output; Owner steps; Checklist).
  Title = the commit subject.
- If the diff touches a guarded path (`.github/workflows/guard.yml`: `.github/`, `.claude/`,
  `CLAUDE.md`, ADRs 0007/0023, `deploy/`, `clusters/`, Flux or a component's `flux/` folder, the
  check tooling, a `policy-exemptions` file, `lab-smoke.yaml`, realm `lab-admin`) → add label `needs-human` and say why in the PR (the `guard` check also adds it). **Never add `human-approved` yourself.**
- Don't merge yourself: the Automerge workflow squash-merges when checks are green and starts
  Deploy. (`hold` label = don't merge.)

## 7. Drive to green

Follow the `steward` skill until the PR is merged. Wait for CI with what the environment offers
(`gh pr checks --watch`, the Monitor tool, or PR activity events). A `needs-human` PR that is
green is done for now: report it and move on.

## 8. After merge

- Check the `vm-smoke` status of the merge commit (posted by the VM verify agent within ~15 min:
  Flux Ready at that commit). Nothing rolls back: `main` is what the VM converges to.
  - Green → done. The `Edge check` workflow then runs for it (ports, redirects, certificate);
    if it fails, open a `fix:` issue with its failing step.
  - Red → the agent has already opened `fix: VM smoke failed on <sha7>` (`bug`, `ready`,
    `priority:high`) with the not-Ready Flux objects and pod events/logs. Link it from the
    issue; don't open a duplicate, don't retry blindly. The fix is a new PR.
- Comment on the issue: one-paragraph summary and the PR link. Close it if still open.
- Remove `in-progress`.

## GitHub calls (keep the output small)

Every byte a tool returns is re-read on each later turn of the session.

- CI state: `pull_request_read` `get_check_runs`, not `list_workflow_runs`.
- Deployed: `gh api repos/<o>/<r>/commits/<sha>/status` where `gh` exists; with the MCP tools,
  `list_workflow_runs` with `resource_id: edge-check.yml`, `perPage: 1` (it starts only on
  `vm-smoke` success), and open `bug` issues titled `fix: VM smoke failed on <sha7>` for red.
- Lists: pass `fields` (or `minimal_output`) and a small `perPage`; skip `body` unless needed.
- Logs: `get_job_logs` with `tail_lines` ≤ 80; widen only if the error isn't there.
- PR activity events: subscribe and wait; don't poll check runs between events.

## Blocked protocol

1. Label `blocked`, remove `in-progress`/`ready`.
2. Comment ONE precise question with 2–3 options and your recommendation, so the owner can
   answer in a single reply from their phone.
3. Push any useful work to the branch (no PR), mention it in the comment, and stop.
   When the owner answers, they relabel `ready` (or `go`).
