---
name: checkin
description: Weekly lab check-in - open a GitHub issue summarizing the week and asking the owner for direction. Used by a weekly routine or on demand.
disable-model-invocation: true
model: sonnet
---

# /checkin

Create ONE issue titled `Check-in: week of <Monday's date>` with label `checkin`, then stop.
Close last week's `checkin` issue if it's still open (comment "superseded").

Body, short and scannable on a phone:

1. **Shipped**: PRs merged in the last 7 days (title + link), and whether their deploys are green.
   Mark with 🔧 each one that changed `infra/`, `platform/keycloak/`, a NetworkPolicy or RBAC:
   these auto-merged without the owner (ADR 0023) and are worth a read.
2. **Waiting on you**: `needs-human` PRs, `human-task` issues (what each unblocks) and `blocked`
   issues, each with its one question restated.
3. **Queue**: number of `ready` issues and the next 3 in nightly order.
4. **Phase position**: current phase (milestone) and % of its issues closed.
5. **What you could read**: the 1–3 PRs or learning-log entries from this week most worth
   reading to learn, one line each on the enterprise lesson.
6. **Suggestions**: at most 3 concrete proposals (reprioritize, split, add, drop), each
   answerable with yes/no.
7. Footer: "Reply with `@claude` to discuss; answers are applied via /roadmap."

Data comes from GitHub (`gh` or `mcp__github__*`), not memory. Repo `xmunozdev/ai-platform-lab`.
