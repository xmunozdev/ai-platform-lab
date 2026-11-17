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

## Decision: option 2
- **Guarded** (`guard.yml`, renames count as both paths): CI, `.claude/`, `CLAUDE.md`, ADRs 0007
  and 0023, `deploy/`, `clusters/`, Flux and every component's `flux/` folder (applied as
  cluster-admin, unseen by `policy.py`), the check tooling, every `policy-exemptions` file,
  `infra/k3s/manifests/lab-smoke.yaml` (the only limit on a PSA-privileged namespace) and realm
  `lab-admin`.
- **Proven**: the rest. `policy.py` fails the vm render on cluster-admin or foreign-role bindings,
  aggregation, escalation (`escalate`/`bind`/`impersonate`, tokens, exec, `nodes/proxy`, CSR
  approval, admission writes, cluster-wide pod create), wildcards on built-in groups, Secret reads
  cluster-wide or in `flux-system`; NetworkPolicies open to every peer, every namespace or the
  internet (wider than /8; out only on :443/:6443); host access, borrowed ServiceAccounts and
  pods in `flux-system`; ServiceAccount-token Secrets; namespaces without PSA baseline or
  `default-deny`; admission objects. Only an owner-approved `policy-exemptions` line gets past one.
  `check.sh` fails when two components define one object (no ServiceAccount or default-deny
  takeover); e2e proves each boundary (ADR 0022); every component is Flux-managed (no VM install.sh).
- `/checkin` marks the week's auto-merged infra PRs for the owner to read after the fact.

## Consequences
- Infra PRs auto-merge on green `check` + `e2e`; chart bumps and Flux wiring still need the owner.
- Rules see rendered objects, not deletions inside a file or intent. Accepted: Flux rollback,
  nightly `e2e --all`, the weekly read-back; `render.sh` sourcing `chart.env` in a read-only CI.

## Enterprise takeaway
Gate the pipeline and the policy engine (Azure Policy, Kyverno), not each change: rules plus an
exception register with owners and reasons, reviewed after the fact.
