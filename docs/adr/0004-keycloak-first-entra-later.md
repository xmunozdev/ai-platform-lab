# ADR 0004: Keycloak as the lab IdP; Entra ID Free later

**Status:** Accepted · 2026-11-01

**Context:** need users, roles, JWTs and token exchange at €0.

**Decision:** Keycloak first (standard RFC 8693); Entra Free as optional second IdP in Phase 9
(Entra OBO is a jwt-bearer grant, needs a card-verified tenant).

**Consequences:** ~1 GB RAM for Keycloak + DB. Concepts transfer; claim names and grants differ.

**Enterprise:** identity comes from the token; the gateway validates and exchanges it. Know the
standard and the Entra flavour.
