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
  validates JWTs. Left: token exchange (RFC 8693).
  *Verify:* no token → 401; Marta's token → 200; expired → 401.

## Next
- **6 MCP gateway** — `contoso-hr` MCP server (`get_my_absences`, `get_team_absences`,
  `get_salary_bands`); CEL authz by role (visibility + per call); token exchange, server filters
  by subject; revocation test; Open WebUI uses `/mcp` with the user's identity.
  *Verify:* Marta can't see salary bands; Luis sees only his team; traces show the user.
- **7 Catalog** — agentregistry (shared Postgres), publish contoso-hr + 2 skills with owner/tier/
  data class, `lab sync` → OpenCode.
  *Verify:* a skill added to the registry appears in OpenCode after sync.
- **8 Autonomous agent** — kagent (minimal), nightly Jira digest → GitHub comment, own Keycloak
  client, least privilege, step/budget limits.
  *Verify:* runs with my laptop off; traces show the agent identity.
- **9 Evals and governance** — golden sets incl. permission + injection cases, calibrated judge,
  eval gate in CI, registry metadata review (AI Act inventory), optional Entra ID as second IdP.
  *Verify:* a bad prompt change fails CI.
