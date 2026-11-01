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
- **The architecture in my own words:** TODO(human)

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
