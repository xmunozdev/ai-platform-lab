# Phases

Phase = milestone, task = issue. Status lives in GitHub; this file is scope and order.

## Done
- **0 Foundations** — WSL2, repo, issues, architecture in my own words.
- **1 Cluster** — k3s, namespaces, quotas, Pod Security, default-deny.
- **2 Model gateway** — agentgateway, aliases `coder`/`fast`/`judge`, failover, laptop tunnel.
- **3 Observability** — OTel collector → Grafana Cloud, gateway traces + metrics, metadata only.
- **4 Tools and fake knowledge** — fake Contoso data, Rovo MCP behind `/mcp`, read-only
  allowlist, tenant binding, `jira-scout` + golden set.

## In progress
- **3b Remote access** — Keycloak, public-gateway + Let's Encrypt, Open WebUI + SearXNG,
  oauth2-proxy (TOTP), `lab` harness. Left: DNS + Secrets (owner), verify on 5G (owner).
  *Verify:* on 5G, MFA login at `code.lab`, a web-search answer with sources, "run `ls`" runs
  nothing, the call shows in Grafana.
- **4b GitOps with Flux** — Flux applies everything from `main`, verify agent posts `vm-smoke`,
  SSH push removed. Left: install verify agent + token (owner), remove old deploy key (owner).
  *Verify:* a merge reaches the VM without SSH from Actions; manual change reverted; bad commit
  → red `vm-smoke` + `fix:` issue.
- **5 Identity** — realm `contoso` (Ana/Luis/Marta), `lab login` + token proxy, gateway
  validates JWTs. Token exchange (RFC 8693) moved to Phase 6.
  *Verify:* no token → 401; Marta's token → 200; expired → 401.

## Next
- **6 MCP gateway** (ADR 0025, #23–#27, #182–#185, #202–#203) — role `manager` + token exchange in
  realm `contoso`; `contoso-hr` MCP server (own image, validates its token, filters by subject);
  federated behind `/mcp` (FailOpen) with per-target exchange; CEL rules by role; revocation
  ≤ 5 min; Open WebUI signs in to `contoso` and calls `/mcp` as the user. Done: pseudonymous `sub` on spans;
  role `manager` and Keycloak's exchange to `contoso-hr`.
  Web research as `/mcp` tools (#217–#220): `web_search` + `web_fetch` on our own server with
  SearXNG in `tools`, the chat drops its built-in search, a `web-research` skill in `contoso-assistant`.
  *Verify:* Marta can't see salary bands; Luis sees only his team; traces show the user; a research
  question is answered from several cited web sources, traced per user.
- **7 Catalog** (ADR 0027) — catalog as code: one `catalog/mcp/<server>.yaml` per MCP server
  (owner, tier, data class, auth, tools with roles) generates the gateway's targets, role rules,
  tenant binding, token exchange and agent tool lists; inventory table in `catalog/README.md`;
  `lab sync` → OpenCode. agentregistry not adopted for now (no gateway config, no authz).
  *Verify:* a tool added in one catalog file is listed for its role and denied to others.
- **8 Autonomous agent** — kagent (minimal), nightly Jira digest → GitHub comment, own Keycloak
  client, least privilege, step/budget limits.
  *Verify:* runs with my laptop off; traces show the agent identity.
- **9 Evals and governance** — golden sets incl. permission + injection cases, calibrated judge,
  eval gate in CI, registry metadata review (AI Act inventory), optional Entra ID as second IdP.
  *Verify:* a bad prompt change fails CI.
