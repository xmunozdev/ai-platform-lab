# ADR 0017: A laptop harness (`lab`) for OpenCode setup and sign-in

- **Status:** Accepted
- **Date:** 2026-11-10
- **Phase:** 3b, 5, 7

## Context
Laptop setup is manual (copy config, open tunnel, set env vars). From Phase 5 OpenCode needs a
Keycloak token on model calls, but 1.19.5 sends only a static key to custom providers. Phase 7
needs a catalog → OpenCode sync (#30).

## Options considered
1. Keep README steps and separate scripts: no new code, but drift and no token refresh.
2. One dependency-free Python CLI `clients/lab/lab.py`, growing one command per phase.
3. A packaged tool (Go/Node): nicer distribution, more tooling than the lab needs.

## Decision
Option 2. v0 (3b): `setup` (pinned OpenCode check, config from the repo template, web search
on, sharing and auto-update off), `tunnel`, `doctor`. Later: `login` + a local token proxy
(Phase 5, #21) and `sync` (Phase 7, replaces `clients/opencode/sync.sh`). One template renders
both the laptop config and the hosted OpenCode ConfigMap; only permissions differ.

## Consequences
- The harness is **convenience, not control** (ADR 0003): every rule stays server-side.
- The SSH target lives in `~/.config/lab/config`, never in Git. The public host names (already
  in `docs/architecture.md`) are `lab.py` defaults that the same file can override (#83).
- It's tested like everything else: unit tests in `scripts/tests/run.sh`, no cluster needed.

## Enterprise takeaway
The developer "golden path": `az login` (MSAL + MFA), managed settings and an internal CLI that
wires coding agents to the company gateway and catalog. The gateway still enforces.
