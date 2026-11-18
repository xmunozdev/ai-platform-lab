# ADR 0022: Lean verification

- **Status:** Accepted (amends ADR 0009 layer 3 and ADR 0021)
- **Date:** 2026-11-16
- **Phase:** 4b

## Context
On `main` (vendored files excluded), 44% of added lines are tests or CI tooling and 15% platform
config, clients or evals; in Phase 4b 49% tests, 31% delivery plumbing, 5% platform config.
`smoke.sh` files (3,692 lines) match the config they test (3,711); 0 of 5 `ready` issues were
platform work. The cause is a rule chain (a smoke check per AC, `/spec`, a blocking reviewer, a
steward that never deletes a check): 5–9 AC and 20–30 checks per issue, a third of them restating
Git or testing upstream products. Smoking the VM (#142) needed an identity, four admission
policies and tests for both.

## Options considered
1. Keep the rules, speed up e2e: the writing and upkeep cost stays.
2. Outcome checks before merge, Flux health after deploy: fewer checks, nothing smokes the VM.

## Decision
Option 2. **D1** a change ships with the checks that prove its outcome (happy path, one denial
plus a control per new security boundary), at most 5 new, usually 2–3. **D2** smokes run on k3d
only (sessions, PR CI, nightly). **D3** deployed = Flux Ready at the commit: the verify agent
only waits for Flux and reports `vm-smoke` (name kept). **D4** no automatic revert PR (#144);
Helm upgrades still roll back, red `vm-smoke` opens a `fix:` issue. **D5** test tooling frozen:
no new e2e modes, tiers, self-tests or check steps unless the owner asks. **D6** no cleanup
sweep: an old check that restates Git or tests upstream is deleted when it breaks or needs edits.

**D7** (owner, #178): PR e2e skips Markdown-only changes and slow, wait-based smoke checks
(`smoke_full`); nightly `--all` runs them. An exception to D5.

## Consequences
Real-provider, Atlassian and Let's Encrypt checks no longer run after a deploy. A deploy that is
healthy to Flux but wrong in behaviour is found by the owner using it, or in Grafana; the real
provider quirks so far (#65, #67) were found that way anyway. `lab-smoke` keeps only reads.

## Enterprise takeaway
Behaviour and security-boundary tests before merge; health signals and monitoring in production;
no full regression suite against production.
