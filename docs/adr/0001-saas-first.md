# ADR 0001: SaaS-first; self-host only what we learn or what holds secrets

**Status:** Accepted · 2026-11-01

**Context:** 8 GB VM; self-hosting Git, CI, observability, wiki would eat it and teach little.

**Decision:** GitHub, Atlassian Free, Grafana Cloud free, free model APIs. Self-host only the
platform layers we study (gateway, identity, catalog, runtimes).

**Consequences:** VM RAM goes to those layers. SaaS sees our data → fake data only (ADR 0006).
Free-tier limits can change any time.

**Enterprise:** build what differentiates or holds policy/secrets; buy commodity.
