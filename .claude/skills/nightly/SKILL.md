---
name: nightly
description: Work through the `ready` queue autonomously - fix own red PRs first, then implement up to N ready issues one after another. Used by a scheduled routine and on demand.
argument-hint: '[max-issues, default 3 | all]'
disable-model-invocation: true
---

# /nightly [N]

Cap: `$ARGUMENTS` issues (`all` = until empty), default 3. Prefer `/nightly 1` per session
(context cost grows with each issue). One issue at a time.

1. **Own PRs first** (don't count): open `claude/` PRs that are red, conflicted or have
   unanswered review → `steward`.
2. **Pick:** opened by `xmunozdev` or `github-actions[bot]` (CLAUDE.md "Trust"), `ready` or `go`, not `blocked`/`in-progress`/`human-task`, dependencies closed. Order: `go`, `bug`,
   `priority:high`, lowest milestone, lowest number. None → step 4.
3. **Build:** `implement` through merge; back to 2 until the cap (blocked counts).
4. **Report** (≤ 8 lines): merged, waiting on `needs-human`, blocked questions, `human-task`
   blockers, next up.
