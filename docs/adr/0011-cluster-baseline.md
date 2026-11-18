# ADR 0011: Cluster baseline with built-in admission

**Status:** Accepted · 2026-11-08

**Context:** one greedy or privileged pod could take down the 8 GB VM; components must inherit
guardrails.

**Decision:** built-in controls in `infra/k3s`, no policy engine (Kyverno/Gatekeeper cost RAM):
memory/pod quotas per namespace (raised in the PR that needs it), LimitRange defaults, PSA
`baseline` enforced + `restricted` warn, default-deny networking with DNS. No CPU quota.

**Consequences:** every chart needs limits that fit its quota. Quotas are ceilings, not
reservations. Request > 256Mi without a limit is rejected.

**Enterprise:** a landing-zone baseline; a policy engine only when built-ins can't express a rule.
