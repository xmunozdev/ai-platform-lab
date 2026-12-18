# ADR 0044: A SaaS tool without user OAuth uses one service identity over fake data, pinned to one team

**Status:** Accepted · 2026-12-18

**Context:** Penpot has no OAuth for third-party apps, so a user's own identity can't be carried to it.
The lab only holds fake designs there, but the gateway must still decide who may read them.

**Decision:** our server (`platform/penpot-mcp`) holds one personal token of a lab-only account (Secret
`penpot-token`, read by its pod only) and is pinned to one team: a file of another team is refused before
any content is returned, and only read commands are sent. The catalog form `auth: service` names that Secret;
the gateway sends nothing. Its tools are callable only by the agents listing them (contoso-coder): a person's
own token and other agents get none, so the shared identity never answers as a user. Rejected: a token per
user (no OAuth to obtain one); a gateway-held credential (the gateway would reach Penpot, not our filter).

**Consequences:** every contoso-coder user sees the same designs; Penpot's audit shows one account, the
gateway's trace names the user. The token expires (180 days) and is replaced by the owner.

**Enterprise:** APIM in front of a SaaS API with a service principal, with the app registration limited to one tenant or workspace.
