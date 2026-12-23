# web-search

Web search and page reading as two `/mcp` tools, `web_search` and `web_fetch`: our MCP server in
`tools` in front of an in-cluster SearXNG and the public web (like APIM in front of a search API).
The gateway authenticates the user, applies the role rule (`employee`) and traces the call with
the user's pseudonymous id; the server gets no credential (catalog `auth: none`, allowed only for
`dataClass: public`). Deps: `observability`, `agentgateway`, `mcp-gateway`.

- Python, MCP SDK 2.3.0 (`MCPServer`), Streamable HTTP, stateless, JSON responses on
  `web-search.tools.svc:8080/mcp`. Code `app/`; unit tests run in `scripts/check.sh` and in the image build.
- `web_search(query)`: query 1-200 chars → SearXNG JSON → ≤ 5 results, each title + http(s) URL
  (≤ 500 chars) + snippet ≤ 300 chars, wrapped as `source: untrusted web content` with a notice not to follow it.
- `web_fetch(url)`: one http(s) page on 80/443 (≤ 5 redirects, 30 s) → text ≤ 8000 chars, same
  label. Each hop's host must resolve only to public addresses; the socket goes to the checked
  address; other schemes, ports, content types, URL credentials refused.
- SearXNG: `platform/experience/open-webui`'s pinned image and settings, in its own Deployment.
- Network: only the `lab-gateway` proxy in `platform` connects to web-search; web-search reaches
  SearXNG, the collector and public :443/:80 (private, CGNAT, link-local, loopback excluded);
  SearXNG is admitted from web-search only and reaches public :443.
- e2e: web-search queries a stand-in (`e2e/mock.yaml`, nginx with fixed `results.json`); the
  real SearXNG still runs, without internet. The stand-in also serves `web_fetch` a page and
  redirects on :80; its host is exempt (`WEB_FETCH_ALLOW_HOSTS`, e2e Flux overlay only).

## Image

`ghcr.io/xmunozdev/web-search:<tag>[@<digest>]`, pinned in `manifests/web-search.yaml`. Workflow
`web-search-image` pushes the tag from `main` (never overwrites one) and prints its digest in the
job summary.

## Gotchas

- The server exports its own MCP spans (tool name, no user) into the gateway's trace: pick the
  gateway's span by `enduser.pseudo.id`, not the first span with `gen_ai.tool.name`.
- Changing `app/`: bump the tag and drop the digest; once pushed, a follow-up PR pins the digest
  from the job summary. Automerge dispatches `web-search-image` (its path list must match).
- `policy-exemptions` exempts all of NetworkPolicy/web-search: keep its internet rule at :80/:443.
- The GHCR package must be public (no pull Secret), else `ImagePullBackOff`, Kustomization
  `web-search` not Ready and `hosted-agents` (which depends on it) held back.

Docs: https://py.sdk.modelcontextprotocol.io/v2/ · https://docs.searxng.org/dev/search_api.html
