# ADR 0027: The MCP catalog is code; agentregistry not adopted for now

**Status:** Accepted · 2026-11-19

**Context:** adding an MCP tool meant editing five places (backend target, role allowlist, tenant
binding, token exchange, agent allow lines). agentregistry v0.4.0 (spike) is a catalog only: it
writes no agentgateway config, has no tool list or role fields, and its OSS build has no authz.

**Decision:** one Git file per server, `catalog/mcp/<server>.yaml` (URL, owner, tier, data class,
auth by `obo` audience or Secret name, tools with roles, read-only, agents). `catalog/mcp.py`
generates the gateway config, the agents' allow lines and the inventory between markers; a test
fails when they are stale. It rejects a tool with no role, a write tool, a name on two servers
and an inline credential. Rejected: agentregistry as source of truth (Postgres over REST, not
Git; writes nothing for agentgateway).

**Consequences:** one reviewed PR per tool change, Flux deploys it. No browse UI; the inventory is
a table in `catalog/README.md`. `check-allowlist.sh` stays as an independent second check.
Revisit a registry when it can feed the gateway or a UI is needed (could be fed from these files).

**Enterprise:** APIOps / Backstage-catalog pattern: API Center or a Backstage catalog fed from
Git, with APIM policy generated from the same entries.
