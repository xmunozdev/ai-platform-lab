# ADR 0004: Keycloak as the lab IdP; Entra ID Free later as a second IdP

- **Status:** Accepted
- **Date:** 2026-11-01
- **Phase:** 5 / 9

## Context
We need users, roles, JWTs and an OBO/token-exchange flow for governance tests, at €0.

## Options considered
1. Keycloak in k3s: open source; standard RFC 8693 token exchange officially supported since
   26.2; costs VM RAM.
2. Entra ID Free: matches work exactly (Entra OBO is a jwt-bearer grant, not RFC 8693); tenant
   creation needs an Azure free account with card verification; Conditional Access and
   group-based assignment need P1.

## Decision
Keycloak first (learn the standard), Entra Free as an optional second IdP in Phase 9
(learn the Entra-specific OBO). agentgateway supports both.

## Consequences
- ~1 GB RAM for Keycloak + DB; consider dev mode or the shared Postgres.
- Concepts transfer; claim names and grant details differ in Entra.

## Enterprise takeaway
Identity comes from the token; the PEP (gateway) validates and exchanges it. Know both the
standard (RFC 8693) and the vendor flavor (Entra OBO).
