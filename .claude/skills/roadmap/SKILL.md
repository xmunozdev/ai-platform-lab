---
name: roadmap
description: Discuss and update the lab's phase plan with the owner - review status, reprioritize, move tasks between phases, add or drop components. Use when the owner wants to talk about the plan, priorities, what's next, or change the phases.
argument-hint: '[topic]'
---

# /roadmap [topic]

`docs/phases.md` = scope and order; phase = milestone, task = issue. Status lives in GitHub.

1. **Status** (≤ 8 lines, from GitHub; fix drift first: a milestone with no open issues is closed,
   Done in `docs/phases.md` and has a `docs/learning-log.md` entry; every deployed component is in
   `docs/architecture.md`'s overview diagram): current phase and % closed, blocked questions,
   `human-task` blockers, `ready` queue, next 3, RAM headroom (`docs/architecture.md`).
2. **Discuss** with a recommendation: what it teaches for the enterprise platform, RAM cost,
   ADR conflicts.
3. **Apply** only what the owner agreed: `docs/phases.md`, issues/milestones (comment why),
   `spec` for new tasks, ADR for lasting decisions.
4. Docs-only PR from a `claude/` branch; reply with the link and ≤ 3 lines.
