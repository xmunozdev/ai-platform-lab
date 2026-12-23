# contoso-hr

Our own MCP server in `tools`: fake HR data, filtered by who is asking (a resource server that
validates its own token, like an API behind Entra OBO; ADR 0025). Deps: `keycloak`,
`observability`, `agentgateway`, `mcp-gateway`.

- Python, MCP SDK 2.3.0 (`MCPServer`), Streamable HTTP, stateless, JSON responses on
  `contoso-hr.tools.svc:8080/mcp`. Code `app/`, data `tenants/contoso/systems/fake-contoso/hr/` (baked in).
- Token: realm `contoso`, `aud: contoso-hr` (the gateway's exchange), RS256, issuer
  `auth.lab.xmunoz.dev/realms/contoso`, not expired; JWKS from Keycloak's Service, cached 5 min.
  Anything else → 401. Rows keyed by `preferred_username` (not editable in the realm); data rules from the token's `groups` plus the HR data.
- Tools: `get_my_absences` (own rows), `get_team_absences` (group `hr`: every team; anyone else:
  their direct reports from the HR data, or a refusal), `get_salary_bands` (groups `hr`/`finance`).
  No realm role is read.
  `book_absence(employee, start, end, requester, approver)`: a write by the approver of a workflow run (ADR 0045): the gateway
  lets only the workflow runner's token call it, and the server books only for group `hr` or the employee's own manager (HR data), who must
  be the `approver`. Bookings live in
  the process (fake, gone on restart) and show in the employee's `get_my_absences`; the log line `audit book_absence …`
  names requester and approver.
- Network: only the `lab-gateway` proxy in `platform` connects; egress to Keycloak and the
  collector (OTLP HTTP; spans carry method and tool names, no arguments).
- Unit tests (`app/test_server.py`) run in `scripts/check.sh` and in the image build.

- Image: `contoso-hr-image` builds it from `app/` and the data (`k8s-component` skill, "Our images"); e2e builds it from the tree as `:e2e`
  and patches the Deployment to it, without the digest.

Docs: https://py.sdk.modelcontextprotocol.io/v2/ · https://pyjwt.readthedocs.io/en/2.15.1/
