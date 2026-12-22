---
name: checkin
description: Weekly lab check-in - open a GitHub issue summarizing the week and asking the owner for direction. Used by a weekly routine or on demand.
disable-model-invocation: true
model: sonnet
---

# /checkin

Create ONE issue `Check-in: week of <Monday>` (label `checkin`); close last week's if open.
Data from GitHub, not memory. Body ≤ 20 lines, phone-readable:

1. **Shipped:** PRs merged in 7 days (title + link), deploy status. 🔧 on those touching
   `infra/`, `platform/identity/keycloak/`, NetworkPolicies or RBAC (auto-merged without the owner).
2. **Waiting on you:** `needs-human` PRs, `human-task` and `blocked` issues (one line each).
3. **Next:** `ready` count, next 3, current phase and % closed.
4. **Lessons added:** one line each for rules added this week to Gotchas, skills or
   `CLAUDE.md` (from the merged diffs); flag `fix:` PRs merged with neither a lesson nor a reason.
5. **Worth reading:** 1–2 PRs, one line on the enterprise lesson.
6. **Suggestions:** ≤ 3 yes/no proposals.
