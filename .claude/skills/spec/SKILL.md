---
name: spec
description: Turn an idea, phase task or `idea` issue into small, buildable GitHub issues with acceptance criteria, plus `human-task` issues for steps only the owner can do. Use when the owner wants to define, refine, split or groom work, or says "spec this".
argument-hint: <idea text | issue number | phase>
---

# /spec

Goal: issues the `implement` skill can finish alone, and owner steps written so they take
minutes from a phone or laptop. This is the one step where the owner's input matters, so ask,
don't guess.

1. **Load context**: `docs/architecture.md`, `docs/phases.md`, `docs/adr/`, open issues (avoid
   duplicates). If given an issue number, read it and its comments. For products involved, check
   the current docs and released versions (0.x products change fast).
2. **Ask** the open questions that change behavior (max 5), each with options and your
   recommendation, in one message. Skip if the work is already unambiguous.
   In an issue thread, ask in one comment and stop until answered.
3. **Draft** issues with `.github/ISSUE_TEMPLATE/task.md` (sections: Goal; Why / enterprise
   mapping; Acceptance criteria; Out of scope; Checks; Owner steps; Size; Depends on):
   - One testable outcome per issue. Size S (≤ ½ day) or M (≤ 1 day); bigger gets split.
   - AC: 2–4 per issue, numbered, each an outcome a user or an attacker would notice ("a request
     without a token to `/v1/chat/completions` gets 401"), never vague ("auth works") and never
     a test list.
   - Checks: the 1–3 `smoke.sh` checks the issue adds (happy path, plus a denial with a control
     for each new security boundary; ADR 0022), and which stand-ins (mock LLM, trace receiver)
     the e2e needs. Nothing restates Git or tests an upstream product.
   - Anything only the owner can do (sign-ups, API keys → Secrets, laptop/WSL steps, VM
     bootstrap, checks through the tunnel) becomes a separate `human-task` issue with numbered,
     copy-pasteable steps and the expected output of each; the build issue lists it under
     "Depends on" only if it truly can't be built without it.
4. **Show** the drafts to the owner. On approval ("ok", "approved", "go"): create the issues
   with `ready` (or `human-task`) + the phase's area label (`infra`, `gateway`, …) and milestone,
   update `docs/phases.md` if tasks changed, and close a replaced issue referencing the new ones.
   Without approval: create them with `spec-review` instead of `ready`.
5. If a decision was made that future work must respect, add a short ADR in `docs/adr/`
   (template `0000-template.md`, next number, ≤ 40 lines).

Doc changes go on a `claude/` branch as a docs-only PR (the Automerge workflow merges it).
