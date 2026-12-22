# contoso-hr

Our own MCP server in `tools`: fake HR data, filtered by who is asking (a resource server that
validates its own token, like an API behind Entra OBO; ADR 0025). Deps: `keycloak`,
`observability`, `agentgateway`.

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

## Image

`ghcr.io/xmunozdev/contoso-hr:<tag>@<digest>`, pinned in `manifests/contoso-hr.yaml`. Workflow
`contoso-hr-image` pushes the tag from `main` (a pushed tag is never overwritten) and prints its
digest in the job summary.

## Gotchas

- Changing `app/` or the data: bump the tag and drop the digest, or the VM keeps the old image;
  once the workflow has pushed it, a follow-up PR must pin the digest from its job summary.
- Automerge's merges start no `push` workflows (`GITHUB_TOKEN`); Automerge dispatches
  `contoso-hr-image` itself when the PR touched its paths. Change both path lists together.
  If a dispatch is lost, run `contoso-hr-image` on `main` by hand; no new tag is needed.
- The GHCR package must be public (no pull Secret); a private one leaves the pod in
  `ImagePullBackOff` and the Flux Kustomization not Ready.
- e2e builds the image from the tree as `:e2e` and imports it into k3d (`install.sh`); the e2e
  Flux overlay patches the Deployment to that image, without the digest.

Docs: https://py.sdk.modelcontextprotocol.io/v2/ · https://pyjwt.readthedocs.io/en/2.15.1/
