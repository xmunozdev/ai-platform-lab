# ADR 0004: Keycloak as the lab IdP

**Status:** Accepted · 2026-11-01 · amended 2026-12-11 (no second IdP)

**Context:** need users, roles, JWTs and token exchange at €0.

**Decision:** Keycloak is the only IdP (standard RFC 8693). No Entra ID as a second IdP: Keycloak
covers users, roles and token exchange; Entra OBO (a jwt-bearer grant) is learned from docs, not run.

**Consequences:** ~1 GB RAM for Keycloak + DB. Concepts transfer; claim names and grants differ.

**Enterprise:** identity comes from the token; the gateway validates and exchanges it. Know the
standard and the Entra flavour.
