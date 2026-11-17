# Handoff: lean testing, finish Phase 4b, back to building

Written 2026-11-16 after a review of the repo at `794b4a5` (PR #164 merged). For the next
Claude session (Opus). The owner has read and agreed with the direction: **less test and
delivery work, more platform work.** Do everything in "The PR" below as ONE pull request from
this branch (`claude/zen-faraday-wwflqa`), then adapt the issues, then stop.

Delete this file in that same PR: its lasting content moves into ADR 0022.

## 1. Why

Measured on `main`, vendored files excluded:

| Measure | Value |
|---|---|
| Lines added that are tests or CI tooling | 44% |
| Lines added that are platform config, clients or evals | 15% |
| Phase 4b: tests / delivery plumbing / platform config | 49% / 31% / 5% |
| `smoke.sh` lines vs. the config they test | 3,692 vs. 3,711 |
| `ready` issues that are platform work | 0 of 5 |

CI is healthy (recent runs almost all green), so the cost is writing and maintaining tests.
The cause is a rule chain: golden rule 2 ("every acceptance criterion has a smoke check"),
`/spec` (AC written as smoke checks), the reviewer (a missing check is blocking), and the
`steward` skill (never delete a smoke check). Each issue became 5–9 AC and 20–30 checks.
About a third of the checks restate Git (image tags, limits, securityContext fields, README
greps) or test upstream products (Flux drift, Helm adoption).

Running the same smokes on the VM made it worse: they create pods and `exec`, so #142 had to
build an identity (`lab-smoke`), four admission policies to fence it, and tests for both.

## 2. Decisions (owner agreed, 2026-11-16)

- **D1. Outcome checks only.** A change ships with the few checks that prove its outcome: the
  happy path a user sees, and each security boundary it adds (one denial plus a control).
  Budget: at most 5 new checks per issue, usually 2–3.
- **D2. Smokes run on k3d only** (sessions, PR CI, nightly). Nothing runs `smoke.sh` on the VM.
- **D3. Deployed = Flux Ready at the commit.** The verify agent from #142 stays, but only
  waits for Flux and reports. Commit status keeps the name `vm-smoke` (renaming is churn); it
  now means "every Kustomization and HelmRelease is Ready at this commit".
- **D4. No automatic revert PR** (#144 dropped). Helm upgrades still roll back by themselves.
  Red `vm-smoke` opens the `fix:` issue, as today.
- **D5. Freeze test tooling.** No new e2e modes, tiers, self-tests or check steps unless the
  owner asks. Close #154, #155, #156, #163.
- **D6. No cleanup sweep.** Existing checks stay. When a PR touches a component and an old
  check of the "restates Git / tests upstream" kind breaks or needs editing, delete it.

What this gives up, so nobody is surprised later: real-provider, Atlassian and Let's Encrypt
checks no longer run after a deploy. A deploy that is healthy to Flux but wrong in behaviour is
found by the owner using it, or in Grafana. So far the real provider quirks (#65, #67) were
found that way anyway.

## 3. The PR

Title: `chore: lean testing rules; verify agent reports Flux health only`.
Guarded paths (`.claude/`, `.github/`, `deploy/`, `infra/`, `scripts/`) → label `needs-human`.
Never add `human-approved`. Mostly deletions; if a step grows past its description, stop and
ask the owner instead of building more.

Order matters: do 3.1 first, so the rest of the work already follows the new rules. **Do not
write new smoke checks or self-tests for this PR** beyond the single one named in 3.3.

### 3.1 Rules and workflow text

| File | Change |
|---|---|
| `CLAUDE.md` golden rule 2 | Replace with the text below |
| `.claude/skills/k8s-component/SKILL.md`, section `smoke.sh` | Replace the bullets with the contract below; in the intro and layout block change "one check per acceptance criterion" to "outcome checks"; in the Flux section drop "`deploy.sh` … still runs its `smoke.sh`" |
| `.claude/skills/spec/SKILL.md` step 3 | AC: 2–4 per issue, each an outcome a user or an attacker would notice, not a test list. "Test notes" becomes "Checks": the 1–3 smoke checks the issue adds |
| `.claude/skills/implement/SKILL.md` | Step 3 "Build smoke-check first" → "Build, then prove": build the config, then add the checks named in the issue (or ≤ 3 under the k8s-component contract). Drop "see it fail first". Step 4: drop the manual idempotency re-run (`e2e.sh` already proves it). Step 6: the PR lists its checks, no AC table |
| `.claude/agents/reviewer.md` item 1 | Replace with the text below; rename the output block `AC → CHECK` to `OUTCOME → CHECK` |
| `.claude/agents/planner.md` | Description and item 2: "Smoke checks per AC" → "Checks": the 1–3 outcome or boundary checks under the k8s-component contract (max 5). Item 3: drop "failing smoke check first". Output block: `**Smoke checks per AC**` → `**Checks**`. Leave `model` and `effort` as they are |
| `.claude/skills/steward/SKILL.md` | "Never delete or weaken a smoke check" → "Never weaken a check of a security boundary or an outcome; deleting a check that restates Git or tests an upstream product is fine (ADR 0022)". Fix any line that says the VM runs smokes |
| `.github/pull_request_template.md` | Replace the "Acceptance criteria → smoke checks" table with `## Checks` (the outcome checks added, max 5); checklist line becomes "Outcome and boundary checks added (max 5), nothing that restates Git" |
| `.github/ISSUE_TEMPLATE/task.md` | AC comment: "2–4 outcomes a user or an attacker would notice". "Test notes" → "Checks" |

Golden rule 2, new text:

```
2. **Prove what matters before merge.** Static checks plus the throwaway k3s cluster
   (`scripts/e2e.sh`). A change ships with the few checks that prove its outcome: the happy
   path, and each security boundary it adds (a denial with a control). Don't test what Git
   already says, what an upstream product documents, or prose in docs. Nothing smoke-tests the
   VM: Flux health is the deploy signal (ADR 0022).
```

`k8s-component` → `smoke.sh` contract, new text:

```
- `set -uo pipefail`; prints `ok <what>` or `FAIL <what>: <detail>`; exits non-zero if any
  check failed. Runs all checks even after a failure. Runs on k3d only (ADR 0022).
- Outcome checks only, at most 5 new ones per issue (usually 2–3):
  - one request through the real path gets the expected answer;
  - each security boundary the change adds: the denied case, plus a control that proves the
    allowed path works in the same run (control fails → print `SKIP`, never `ok`).
- Never check:
  - fields of objects that come from this repo's manifests or values (images, chart versions,
    requests/limits, securityContext, ports, PVC settings): `scripts/policy.py` and Git cover them;
  - what an upstream product documents (Flux drift and pruning, Helm adoption, field managers);
  - README or docs text;
  - anything only the VM has (real providers, Atlassian, Let's Encrypt): no new `LAB_ENV=vm`
    branches.
- Check from inside the cluster with a pinned curl/busybox pod; use the stand-ins in `e2e/`.
- Never assert the absence of something a later issue will add.
- Existing checks: leave them. If one of the "never check" kind breaks or needs editing while
  you change a component, delete it. No cleanup sweeps.
```

Reviewer item 1, new text:

```
1. **Outcome coverage**: the issue's outcome has at least one check that would fail without
   the change, and each new security boundary has a denial with a control. Blocking: no such
   check; a check that always passes; a NEW check that restates Git, tests an upstream product
   or greps docs (ask to delete it); more than 5 new checks. A missing per-AC check is not a
   finding.
```

### 3.2 Nothing smokes the VM

- `deploy/deploy.sh`: delete the smoke lock block and the `for c … smoke.sh` loop. Keep the
  Flux wait, the `current` symlink and the release pruning; a failed Flux wait still rolls
  back. Fix the header comment. (#146 later removes the file.)
- `scripts/tests/run.sh` around line 299: the deploy test now expects **no** smoke calls.
  Edit the expectation; don't add a test.

### 3.3 Verify agent: Flux health only

`deploy/verify.sh`, smallest diff that works:

- Keep everything up to and including the artifact fetch, digest check, extract and
  `install-tools` call. Reason: that call is how pinned `gitleaks` reaches the VM, and the red
  report is scanned with it. Reduce `INSTALL_ONLY` to `kubectl gitleaks`.
- Delete: `BUDGET`, `SMOKE_LOCK` and its `flock`, `LAB_ENV`, the component ordering, the smoke
  loop, and the "smokes failed" report block.
- After the tools step: post `success` ("Flux applied <sha7>: every Kustomization and
  HelmRelease is Ready"), then `done_with`.
- **Bug fix (stuck status):** today `done_with` saves the commit as verified *before* the
  status and issue are posted, and POSTs are not retried, so one GitHub error leaves the commit
  `pending` forever. Report first, save state after, in all three places (success, Flux not
  Ready, fetch failed). A failed report is then retried the next minute; a repeated red finds
  the open issue by title and comments on it, so no duplicate issue.
- Fix the header comment and `deploy/lab-verify.service` comment (no 14-minute smoke budget).

`scripts/tests/verify.sh`: delete the tests that need a smoke run (3, 4, 7's smoke parts) and
move test 6 (gitleaks) to the Flux-not-Ready path, or delete it if that is not a few lines.
Add exactly one test: a failed status POST leaves the state unsaved and the next run retries.

### 3.4 Remove the rights nothing uses any more

Deletion only, in `infra/k3s/manifests/lab-smoke.yaml`:

- Delete: ClusterRoles `lab-smoke-probe` and `lab-smoke-proxy` with all their RoleBindings,
  Roles/RoleBindings `lab-smoke-flux` and `lab-smoke-cert`, and the three policies keyed on the
  user with their bindings: `lab-smoke-writes`, `lab-smoke-pods`, `lab-smoke-exec`.
- Keep: namespace `lab-smoke` with its LimitRange, quota and policy `lab-smoke-probes` (the
  smokes' node-network probes run there on k3d), and `lab-smoke-read` (the agent reads Flux
  objects with it).
- `infra/k3s/smoke.sh`: delete the whole `#142` block (namespace check, can-i matrix, the
  admission-policy denial checks). Keep `scripts/lib/smoke.sh` as it is: the other smokes
  source it, and on k3d they run as admin.
- `platform/cert-manager/smoke.sh` (the `as_lab` Certificate dry-run check, around line 72):
  delete that check. It is the only use of `as_lab` outside `infra/k3s/smoke.sh`.

Flux prunes the removed objects on the VM. If e2e for this step is red twice, take step 3.4
out of the PR, open an `idea` issue for it, and ship the rest.

### 3.5 Docs

- **ADR 0022 "Lean verification"** (≤ 40 lines, template `docs/adr/0000-template.md`):
  context = section 1 numbers; decision = D1–D6; consequences = the "gives up" paragraph;
  enterprise takeaway = behaviour and boundary tests before merge, health signals and
  monitoring in production, no full regression suite against production. Amends ADR 0009
  (layer 3) and ADR 0021 (verify agent no longer runs smokes, no revert PR).
- ADR 0021 and ADR 0009: one amendment line each pointing to 0022.
- `docs/phases.md` Phase 4b: #142 line → "verify agent reports Flux health as `vm-smoke`";
  strike #144 ("dropped, ADR 0022"); #146 → "Remove the SSH push path"; fix the phase's Verify
  line (no revert PR: "a bad commit gives a red `vm-smoke` and a `fix:` issue").
- `docs/architecture.md`, `deploy/README.md`, `infra/k3s/README.md`, `platform/flux/README.md`:
  change only sentences and diagram edges that are now false (the agent running smokes,
  `lab-smoke` probe/exec rights, the smoke lock). Don't rewrite sections.
- Delete this file.

### 3.6 Verify and ship

`scripts/check.sh`, `scripts/tests/run.sh`, then `scripts/e2e.sh infra/k3s platform/cert-manager`
(plus any other component whose smoke you edited). One reviewer round. PR body: what changed,
Why / enterprise mapping (delivery layer; ADR 0022), owner steps = "label `human-approved`,
then #143".

## 4. Issues to adapt (same session, after the PR is open)

| Issue | Action |
|---|---|
| #144 revert PR | Close as not planned: "Dropped by ADR 0022 (D4)." |
| #154, #155 smoke tiers | Close as not planned: "Test tooling is frozen (ADR 0022, D5)." |
| #156, #163 | Close as not planned, same comment |
| #99, #161, #91 | Leave as `idea` |
| #143 owner installs the agent | Edit: do it after this PR is merged and its Deploy run is green (the bootstrap copies `verify.sh` from `/srv/ai-platform-lab/current`). If the owner already ran it, they re-run step 2 once. Step 4's expected log line and step 5: `vm-smoke` green = Flux Ready at that commit. Token permissions unchanged (commit statuses RW, issues RW) |
| #146 remove SSH push | Edit: drop "Depends on #144"; AC2: delete `deploy.sh` entirely; AC5: drop "revert PR"; AC6: no new tests, edit or delete the ones that break. AC4 has an open question for the owner, below. Keep `ready` |
| #147 phase verify | Edit step 5: a `test:` PR that sets a bad image tag on one plain-manifest Deployment → `vm-smoke` red about 15 minutes later and a `fix:` issue with Flux and inspect output; Claude reverts with a normal PR. No automatic revert PR |

Open question for the owner on #146 AC4 (ask it in the issue, one comment, blocked protocol
only if you are implementing #146): once `deploy.sh` is gone, where does the owner get the
`deploy/` folder to re-run `bootstrap-vm.sh`? Options: (a) the verify agent keeps its fetched
tree at `/srv/ai-platform-lab/current` (it already fetches it; recommended), (b) the owner
downloads the tarball from GitHub.

## 5. Owner steps

1. Label the PR `human-approved` (it touches guarded paths).
2. Do #143 (token and bootstrap re-run) once the PR's Deploy run is green.
3. Run `/spec Phase 5` with the new rules. Phase 5's own goal is the model: no token → 401,
   Marta's token → 200, expired token → 401. Three checks, plus a boundary check or two.

#146 and #147 are cleanup with a security benefit (CI holds no SSH key). They do not block
Phase 5; schedule them when convenient.

## 6. What not to do

- Don't add Flux notification-controller. It was the suggestion before #164 merged; reusing the
  merged agent is now cheaper.
- Don't prune old smokes in bulk, re-tier them, or speed up e2e (D5, D6).
- Don't add checks, self-tests or check.sh steps to "cover" this PR.
- Don't rename `vm-smoke`.
- Don't touch the VM, the `human-approved` label, or `main`.
