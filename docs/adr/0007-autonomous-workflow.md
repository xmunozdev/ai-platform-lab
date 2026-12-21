# ADR 0007: Autonomous issue-to-PR workflow

**Status:** Accepted · 2026-11-07 (guarded paths: ADRs 0023, 0047)

**Context:** the plan-approve-build-together loop was slow; the owner prefers reading results.

**Decision:**
- Owner decides *what* (`/roadmap`, `/spec`); Claude builds each `ready` issue end to end
  (`/implement`, `/nightly`), one issue per session.
- Labels: `idea` → `spec-review` → `ready` → `in-progress` → PR → deployed; `blocked`,
  `human-task`, `needs-human`.
- Guarded paths (`scripts/lib/guarded.sh`) need the owner's `human-approved`; the rest
  auto-merges on green CI.
- Learning by reading: PR "Why", and a learning-log entry per phase.

**Consequences:** throughput doesn't depend on the owner's time; learning is shallower unless
the owner reads.

**Enterprise:** humans own intent and risk; automation owns the routine path behind gates.
