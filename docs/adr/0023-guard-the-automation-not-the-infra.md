# ADR 0023: Guard the automation, not the infra

**Status:** Accepted · 2026-11-17 (narrows ADR 0007; authorization paths guarded too: ADR 0047)

**Context:** with infra guarded, most PRs waited for `human-approved`; the label became routine.

**Decision:**
- **Guarded** (source of truth `scripts/lib/guarded.sh`): CI, `.claude/`, `CLAUDE.md`, ADRs
  0007/0023, `deploy/`, `clusters/`, every `flux/` folder but the e2e overlays (`flux/e2e/`),
  check tooling but its self-tests (`scripts/tests/`), `policy-exemptions` files,
  `infra/k3s/manifests/lab-smoke.yaml`, realm `lab-admin`, and realm `contoso` in a `portal/` PR (the agent builder adds a Keycloak client; the same file in a `claude/` PR stays proven by rules). A push keeps the approval only if the
  PR's own changes to guarded files are unchanged; only one the owner set, not an app, counts (ADR 0047).
- **Proven by rules** (everything else): `policy.py` rejects dangerous RBAC (cluster-admin,
  escalation, tokens, exec, wildcards, cluster-wide Secret reads), open NetworkPolicies
  (every peer, internet in, internet out beyond :443/:6443), host access, borrowed
  ServiceAccounts, namespaces without PSA baseline or default-deny, admission objects. Only an
  owner-approved `policy-exemptions` line gets past one. `check.sh` fails when two components
  define the same object.
- `/checkin` flags the week's auto-merged infra PRs to read afterwards.

**Consequences:** infra PRs auto-merge on green CI. Rules see rendered objects, not intent;
accepted with Flux rollback, nightly e2e and the weekly read-back.

**Enterprise:** gate the pipeline and the policy engine (Azure Policy, Kyverno) with an
exception register, not every change.
