# penpot-mcp

Read-only Penpot designs as three `/mcp` tools: our MCP server in front of Penpot's cloud API,
holding one service token (like APIM in front of a SaaS API that has no user OAuth). Image only
for now; the Deployment and catalog entry come later. Deps: none.

- Python, MCP SDK 2.3.0 (`MCPServer`), Streamable HTTP, stateless, JSON responses on `:8080/mcp`.
  Code `app/`; unit tests (against a Penpot stand-in) run in the image build.
- `list_designs()`: files of the pinned team (id, name, project), ≤ 50.
- `get_design(file_id)`: pages, frames with their texts, components; capped (10 pages, 50 frames,
  40 texts of ≤ 300 chars per frame, 100 components).
- `get_design_tokens(file_id)`: colors, typographies and design tokens (DTCG, clipped).
- Every answer is labelled `source: untrusted design content` with a notice not to follow it.
- Pinned to `PENPOT_TEAM_ID`: a file whose project belongs to another team is refused before any
  content is returned. Only read commands are sent (`READ_COMMANDS`); the token comes from env
  `PENPOT_TOKEN` (a Secret) and never appears in answers, errors or logs. `PENPOT_URL` defaults to
  `https://design.penpot.app`.

## Image

`ghcr.io/xmunozdev/penpot-mcp:<tag>`, tag set in `.github/workflows/penpot-mcp-image.yml` (guarded).
It pushes from `main` and never overwrites a tag; the digest is in the job summary.

## Gotchas

- Penpot needs the `access-tokens` flag for personal tokens; calls use `Authorization: Token …`
  on `/api/rpc/command/<name>` with JSON (camelCase keys in answers).
- `get-file-tokens` needs Penpot ≥ 2.20; on 400/404 the tokens field is empty, other errors fail.
  Redirects are never followed (the token would go along).
- Changing `app/`: bump the tag in the workflow. The stand-in is not Penpot's real encoding: read one
  real file from the laptop and record what differs here.
- The GHCR package must be public (no pull Secret), else `ImagePullBackOff`.

Docs: https://help.penpot.app/technical-guide/integration/ · https://py.sdk.modelcontextprotocol.io/v2/
