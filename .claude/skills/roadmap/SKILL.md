---
name: roadmap
description: Discuss and update the lab's phase plan with the owner - review status, reprioritize, move tasks between phases, add or drop components. Use when the owner wants to talk about the plan, priorities, what's next, or change the phases.
argument-hint: '[topic]'
---

# /roadmap [topic]

`docs/phases.md` is the single source of truth for scope and order; each phase is a milestone
and each task an issue.

1. **Status first**: summarize in ≤ 10 lines: done since last change, in progress, `blocked`
   (with their questions), open `human-task` issues, `ready` queue depth, the next 3 items, and
   VM RAM headroom (`docs/architecture.md` §7). Pull this from issues/PRs, not memory.
2. **Discuss** the owner's topic. Bring trade-offs and a recommendation, framed by what it
   teaches for the enterprise platform (`docs/architecture.md` §4) and what it costs on the
   8 GB VM. Flag anything that conflicts with an ADR.
3. **Apply** only what the owner agreed to:
   - Edit `docs/phases.md` (and `docs/architecture.md` if components or flows change).
   - Relabel/close issues that moved or were dropped (comment why); move milestones.
   - For new or changed tasks, run the `spec` flow to produce `ready`/`human-task` issues.
   - Record lasting decisions as an ADR.
4. Commit on a `claude/roadmap-<yyyy-mm-dd>` branch, open a docs-only PR (merged by the
   Automerge workflow), and reply with the PR link plus a 3-line summary of what changed.
