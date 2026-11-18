# ADR 0015: Cross-namespace gateway policy refs need a ReferenceGrant

**Status:** Accepted · 2026-11-10

**Context:** v1.7.0's default `AGW_BACKEND_REF_GRANT_MODE=route` ignores grants for policies,
though the CRD says they're required.

**Decision:** run the controller with `route-and-policy`; each cross-namespace ref gets a grant
in the target's folder, as narrow as one Service.

**Consequences:** a missing grant fails silently (`Accepted=True`, no traffic): smoke checks the
effect. Re-check on every upgrade.

**Enterprise:** the target's owner opts in (like Private Endpoint approvals).
