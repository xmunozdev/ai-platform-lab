---
name: spec
description: Turn an idea, phase task or `idea` issue into small, buildable GitHub issues with acceptance criteria, plus `human-task` issues for steps only the owner can do. Use when the owner wants to define, refine, split or groom work, or says "spec this".
argument-hint: <idea text | issue number | phase>
---

# /spec

The one step where the owner's input matters: ask, don't guess.

1. **Context:** `docs/architecture.md`, `docs/phases.md`, relevant ADRs, open issues (no
   duplicates), current docs of the products involved.
2. **Ask** the open questions that change behaviour (≤ 5), each with options and a
   recommendation, in one message. Skip if unambiguous.
3. **Draft** with `.github/ISSUE_TEMPLATE/task.md`:
   - one testable outcome per issue, size S (≤ ½ day) or M (≤ 1 day);
   - 2–4 numbered AC, each something a user or attacker would notice ("no token → 401");
   - Checks: 1–3 smoke checks (happy path + denial with a control per new boundary; outcomes
     only, never "runs image X" or "has limits") and the e2e stand-ins needed;
   - owner-only steps → separate `human-task` issue with copy-pasteable steps and expected output.
4. **Show** the drafts. On approval create them `ready` (or `human-task`) with area label and
   milestone; otherwise `spec-review`. Update `docs/phases.md` if tasks changed.
5. Lasting decision → short ADR (`docs/adr/0000-template.md`).
