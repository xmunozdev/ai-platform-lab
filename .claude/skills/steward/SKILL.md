---
name: steward
description: Conventions for driving an ai-platform-lab PR to merged and deployed - CI failures, e2e failures, review comments, merge conflicts, auto-merge, failed deploys. Use whenever handling CI or review events on a claude/ PR.
---

# Steward: driving a PR to green

Repo conventions that take precedence over generic habits:

- **Merge strategy**: the Automerge workflow squash-merges `claude/` PRs when the required
  checks and `guard` are green, then starts Deploy and closes the linked issues. On a conflict,
  merge `origin/main` into the branch (no rebase, no force-push).
- **CI red**: reproduce locally with the failing step's command (`scripts/check.sh` for static
  checks, `scripts/e2e.sh <components>` for e2e), fix the root cause, re-run both, push.
  E2E failure: read the job's dumped pod events/logs; keep the cluster
  (`E2E_KEEP=1 scripts/e2e.sh …`) to debug with `kubectl --context k3d-lab`.
- **Never**: weaken a check of a security boundary or an outcome (deleting a check that restates
  Git or tests an upstream product is fine, ADR 0022), loosen a policy rule (limits, pinning, secrets),
  add a policy exception without a one-line reason, apply anything to the VM, push to `main`.
- **One push per round**: every push starts a full CI run. Collect all fixes for the current CI
  result and review comments into one validated push.
- **Review comments**: small, clear asks → implement and reply in one line with the commit.
  Disagreement or large asks → reply with reasoning and a proposal; if it needs the owner's
  call, use the implement skill's blocked protocol.
- **Proactiveness**: high. Fix everything on the PR that's yours without asking. The only things
  that wait for the owner are `needs-human` approvals, `human-task` steps and blocked questions.
- **Small tool output**: follow "GitHub calls" in `.claude/skills/implement/SKILL.md`.
- **Done** = merged, and `vm-smoke` green on the merge commit (Flux Ready at it). If it goes
  red, follow step 8 of `.claude/skills/implement/SKILL.md` (the `fix:` issue).
