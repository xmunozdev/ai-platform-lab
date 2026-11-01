# ADR 0001: SaaS-first, self-host only what we want to learn or what holds secrets

- **Status:** Accepted
- **Date:** 2026-11-01
- **Phase:** 0

## Context
The VM has 4 vCPU / 8 GB. Hosting everything (Git, CI, observability backend, wiki) would
consume it and our time without teaching much about AI platforms.

## Options considered
1. Self-host everything (Gitea, Phoenix/Langfuse, etc.): full control, heavy, high ops burden.
2. SaaS-first: GitHub, Atlassian Free, Grafana Cloud free, free model APIs; self-host only the
   platform layers we want to learn (gateway, identity, catalog, runtime).

## Decision
Option 2.

## Consequences
- VM resources go to the layers we are studying.
- SaaS sees our prompts/code → **fake data only** (ADR 0006).
- Dependence on free-tier limits that can change without notice.

## Enterprise takeaway
Same buy-vs-build judgment as the hub: build what differentiates or holds secrets/policy,
buy commodity.
