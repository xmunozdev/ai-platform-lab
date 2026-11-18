# ADR 0003: OpenCode for interactive agents; kagent only for unattended ones

**Status:** Accepted · 2026-11-01

**Context:** agents need a runtime. kagent is Kubernetes-native but heavy and awkward for coding.

**Decision:** OpenCode on the laptop now; kagent in Phase 8 for agents that run without me.

**Consequences:** saves VM RAM; both runtimes share gateway, tools, skills, catalog. Agent
files are convenience, not control: enforce tool access at the gateway.

**Enterprise:** interactive agents act as the user; autonomous ones need their own runtime and
identity. One catalog, two runtimes.
