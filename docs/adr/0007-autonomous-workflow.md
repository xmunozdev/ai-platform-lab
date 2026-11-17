# ADR 0007: Autonomous issue-to-PR workflow

- **Status:** Accepted (supersedes the step-by-step teaching rules in `CLAUDE.md`); guarded paths narrowed by ADR 0023
- **Date:** 2026-11-07
- **Phase:** all

## Context
Phase 0 used a teaching loop: plan → approve → build together → owner verifies. It is slow, and
the owner now prefers to learn by reading finished work. The sibling project `habit-quest` already
runs an autonomous workflow that works well (its ADRs 0005 and 0010).

## Options considered
1. Keep the teaching loop: deep learning per step; every task waits on the owner.
2. Reuse the habit-quest workflow: the owner decides *what* (`/roadmap`, `/spec`); Claude builds
   each `ready` issue end to end (`/implement`, `/nightly`). Risky paths need the owner's label.

## Decision
Option 2.
- Lifecycle labels: `idea` → `spec-review` → `ready` → `in-progress` → PR → merged → deployed;
  `blocked` (one question for the owner), `needs-human` (guarded paths), `human-task` (only the
  owner can do it: sign-ups, API keys, laptop steps, the one-time VM bootstrap).
- Guarded paths need the owner's `human-approved` label: `infra/`, `platform/keycloak/`, any
  NetworkPolicy, `deploy/`, `.github/`, `.claude/` (later also cluster-wide RBAC/CRDs and the
  check tooling; the list lives in `.github/workflows/guard.yml`). Everything else auto-merges
  on green CI.
- Models: Sonnet builds; Opus plans M issues and new patterns, reviews M issues, runs `/spec`,
  `/roadmap`, `/checkin`. One issue per session.
- Learning moves to reading: each PR has a "Why / enterprise mapping" section, and Claude writes
  the `docs/learning-log.md` entry when a phase's milestone closes. No `TODO(human)` pieces.

## Consequences
- Throughput no longer depends on the owner's free time; the owner reviews outcomes, not steps.
- Learning is shallower unless the owner reads the PRs. Watch for that at each phase close.

## Enterprise takeaway
Same split as a platform team: humans own intent and risk decisions (specs, guarded changes);
automation owns the routine path, behind tests and policy gates.
