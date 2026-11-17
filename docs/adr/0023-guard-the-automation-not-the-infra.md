# ADR 0023: Guard the automation, not the infra

- **Status:** Accepted (narrows ADR 0007's guarded paths)
- **Date:** 2026-11-17
- **Phase:** all

## Context
The lab is now mostly infra. With `infra/`, `platform/keycloak/`, every NetworkPolicy and every
ClusterRole/CRD guarded, most PRs waited for the owner's `human-approved`, and the guard's
`kind:` scan also matched scripts that merely mention those kinds. The label became routine.

## Options considered
1. Keep the paths: owner reviews every infra change; throughput depends on the owner.
2. Guard only what controls the automation; replace the owner's look at infra with machine rules.

## Decision
Option 2.
- **Guarded** (`.github/workflows/guard.yml`): `.github/`, `.claude/`, `CLAUDE.md`, `deploy/`,
  `platform/flux/`, `clusters/`, the check tooling (`scripts/check.sh`, `e2e.sh`, `render.sh`,
  `policy.py`, `install-tools.sh`, `lib/`, `tests/`), every `policy-exemptions` file and the
  owner's realm `lab-admin`. If an agent could change these, it could switch off the gate.
- **Proven, not guarded**: everything else, infra included. `scripts/policy.py` fails the vm
  render on RBAC that binds `cluster-admin`, uses `escalate`/`bind`/`impersonate`, `*` verbs or
  writes `*` on built-in groups, or reads Secrets cluster-wide; and on NetworkPolicies that admit
  every peer, the whole internet in, or the internet out beyond :443/:6443. An owner-approved
  `policy-exemptions` line (with its reason) is the only way past a rule. e2e proves each new
  boundary with a denial and a control (ADR 0022).
- Component checks live next to their component; `scripts/tests/` tests only the tooling.
- `/checkin` lists the week's merged infra PRs for the owner to read after the fact.

## Consequences
- Infra PRs auto-merge on green `check` + `e2e`; the owner approves only gate changes and new
  powerful grants. Flux health and rollback (ADR 0022), nightly `e2e --all` and `hold` remain.
- The rules see the rendered vm manifests, not intent: a narrow-looking policy can still be
  wrong. The weekly read-back is the compensating control.

## Enterprise takeaway
Platform teams gate the pipeline and the policy engine (OPA/Kyverno, Azure Policy), not each
change: rules plus an exception register with owners and reasons, reviewed after the fact.
