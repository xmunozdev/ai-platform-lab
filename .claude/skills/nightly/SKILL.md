---
name: nightly
description: Work through the `ready` queue autonomously - fix own red PRs first, then implement up to N ready issues one after another. Used by a scheduled routine and on demand.
argument-hint: '[max-issues, default 3 | all]'
disable-model-invocation: true
---

# /nightly [N]

Cap: `$ARGUMENTS` issues if given (`all` = until the queue is empty), else **3**.
Prefer `/nightly 1` per session: every request re-reads the whole session, so one session with
N issues costs much more than N fresh ones (ADR 0007). Build on Sonnet (`/model sonnet`) unless
an issue is M with a new component. Never start the next issue while the previous PR is open.

GitHub access: `gh` if present, otherwise `mcp__github__*` tools. Repo `xmunozdev/ai-platform-lab`.

1. **Own PRs first.** List open PRs from `claude/` branches. For each that is red, conflicted or
   has unanswered review threads, follow `.claude/skills/steward/SKILL.md` until it is green or
   blocked. These don't count against the cap.
2. **Pick.** Open issues labelled `ready`, excluding `blocked`, `in-progress`, `human-task`, and
   any whose "Depends on" issues are still open. Order: `bug` first, then `priority:high`, then
   lowest milestone (phase), then lowest issue number. None left → go to 4.
3. **Build.** Read `.claude/skills/implement/SKILL.md` and follow it for the picked issue,
   through merge (step 8). Then return to 2 until the cap is reached. A blocked issue counts
   toward the cap; move on to the next one.
4. **Report.** End with a short summary: merged PRs, PRs waiting on `needs-human`, blocked
   issues and their questions, open `human-task` issues that block the queue, and what's next.
   If the queue is empty and nothing is blocked, say so and suggest `/spec` on the next phase.
