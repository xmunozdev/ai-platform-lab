# ADR 0017: A laptop harness (`lab`)

**Status:** Accepted · 2026-11-10

**Context:** manual laptop setup drifts; OpenCode 1.19.5 sends only a static key, but the
gateway needs a refreshed Keycloak token; Phase 7 needs catalog sync.

**Decision:** one stdlib Python CLI `clients/lab/lab.py`, growing per phase: `setup`, `tunnel`,
`doctor`, `login` + local token `proxy`, later `sync`. Rejected a packaged Go/Node tool.

**Consequences:** convenience, not control: every rule stays server-side. Local settings in
`~/.config/lab/config`. Unit-tested without a cluster.

**Enterprise:** the developer golden path (`az login` + managed settings + internal CLI).
