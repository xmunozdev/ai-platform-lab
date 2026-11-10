# ADR 0015: Cross-namespace gateway policy refs need a ReferenceGrant

- **Status:** Accepted
- **Date:** 2026-11-10
- **Phase:** 3

## Context
The gateway's tracing policy (in `platform`) names the OTel collector Service in `observability`
(#14). The v1.7.0 CRD says such a `backendRef` "requires a ReferenceGrant in the referent
namespace", but the controller's default `AGW_BACKEND_REF_GRANT_MODE=route` checks grants only
for routes: a policy's cross-namespace ref works without one. Tested on k3d: in mode
`route-and-policy` a missing grant stops the traffic, yet the policy still reports `Accepted=True`.

## Options considered
1. `route-and-policy`: deny by default, the target namespace's owner opts in. Every later
   cross-namespace policy ref (Phase 5 JWKS in `identity`) needs its own grant.
2. Keep `route`, ship the grant as documentation: less to maintain, but it protects nothing.
3. No grant at all: simplest, and any policy in `platform` can point at any Service.

## Decision
Option 1 (owner, #14): the controller runs with `route-and-policy`, and each cross-namespace
reference gets a ReferenceGrant in the target's component folder, as narrow as one Service.

## Consequences
- Phase 5+ policies that reach `identity`, `tools` or `agents` add a grant there.
- A missing grant fails silently (`Accepted=True`, no traffic). Smoke proves the effect
  (e2e deletes the grant, sees no trace, restores it), not just the status.
- Re-check the mode's behaviour on every agentgateway upgrade.

## Enterprise takeaway
Cross-boundary references are opt-in by the owner of the target, never just by the caller. That
is the same model as Private Endpoint approvals or RBAC on a shared Log Analytics workspace: the
gateway team can't wire itself into another team's service without that team's consent.
