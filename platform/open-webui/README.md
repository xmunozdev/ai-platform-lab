# Open WebUI (hosted chat) + SearXNG

**Phase:** 3b · **Status:** built (#88), behind the oauth2-proxy login (#82)

Open WebUI is the lab's hosted chat for the phone, in `agents` (ADR 0018). It offers only the
`lab-gateway` aliases (`coder`, `fast`, `judge`), searches the web through an in-cluster SearXNG,
runs no code, and keeps chat history on a PVC. It trusts the user only through the
`X-Forwarded-Email` header set by oauth2-proxy (#82), and only oauth2-proxy may connect to it.

**Enterprise mapping:** L3 experience layer (`docs/architecture.md` §4). The chat UI is a thin,
untrusted client, like Copilot or ChatGPT Enterprise's UI: the identity-aware edge logs the user
in, and the AI gateway authorizes every model call. Coding agents (OpenCode) stay on the laptop.
ADR 0018 records why the hosted OpenCode was dropped: its server API runs commands by design.

## How it works

- **Open WebUI** `v0.13.3-slim` (no bundled models, no torch, ~300Mi). Env vars only, with
  `ENABLE_PERSISTENT_CONFIG=false`: the env is the only truth. Admin UI changes last only until
  the next restart.
- **Admin:** `WEBUI_ADMIN_EMAIL=owner@lab.xmunoz.dev` is created at the first start, with a
  password that is random per start and never usable (with a trusted header, sign-in ignores
  passwords). Your Keycloak `lab-admin` user must have this email (#84). Any other email signs
  in as `pending`, and an admin must approve it.
- **Models:** `OPENAI_API_BASE_URLS` → `lab-gateway`'s listener `chat` (:8080), which serves
  `/v1/models` with the three aliases only. `OPENAI_API_KEYS` is the static key from Secret
  `lab-gateway-chat-key` (#22, ADR 0024): a service credential, so the gateway sees "Open WebUI",
  not the signed-in user. Ollama is off.
- **Web search:** `WEB_SEARCH_ENGINE=searxng`. Results are passed to the model as-is: no
  embeddings, no retrieval, no page loader (the three `BYPASS_*` flags), so no embedding model
  is loaded or downloaded. In the chat, turn on *Web Search* in the message box.
- **SearXNG** (`searxng/searxng:2026.11.9-57ff753ad`, rolling release): the image's default
  engines plus `settings.yml` from the ConfigMap `searxng-settings` (JSON output on, limiter and
  image proxy off, not public; [settings docs](https://docs.searxng.org/admin/settings/index.html),
  rolling release, so the docs match the pinned date closely). It is the only pod here with internet egress. Its `secret_key`
  is random per start: it signs only the image proxy and the limiter, both off. The image listens
  on `::`, so `GRANIAN_HOST=0.0.0.0` (k3s is IPv4 single-stack).
- **History:** SQLite in `/app/backend/data` on PVC `open-webui-data` (1Gi, `local-path`, RWO),
  strategy `Recreate`. Fake data only, no backup. The volume lives on the node's disk.

### Env vars (v0.13.3)

Source of truth for the pinned version: `backend/open_webui/config.py` and `env.py` at tag
[v0.13.3](https://github.com/open-webui/open-webui/tree/v0.13.3/backend/open_webui).
[docs.openwebui.com](https://docs.openwebui.com/reference/env-configuration) describes the
latest release only.

| Group | Vars | Value |
|---|---|---|
| Auth | `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` | `X-Forwarded-Email` (no role header: a header must never grant admin) |
| | `WEBUI_ADMIN_EMAIL`, `WEBUI_ADMIN_NAME` | `owner@lab.xmunoz.dev`, `Owner` |
| | `DEFAULT_USER_ROLE` | `pending` |
| | `ENABLE_SIGNUP`, `ENABLE_LOGIN_FORM`, `ENABLE_PASSWORD_CHANGE_FORM`, `ENABLE_API_KEYS` | `false` |
| | `JWT_EXPIRES_IN` | `12h` (like the oauth2-proxy session) |
| | `CORS_ALLOW_ORIGIN` | `https://code.lab.xmunoz.dev` |
| | `WEBUI_SECRET_KEY` | Secret `open-webui` key `secret-key` |
| Models | `ENABLE_OLLAMA_API` / `ENABLE_OPENAI_API` | `false` / `true` |
| | `OPENAI_API_BASE_URLS`, `OPENAI_API_KEYS` | `http://lab-gateway.platform.svc.cluster.local:8080/v1`, Secret `lab-gateway-chat-key` |
| | `DEFAULT_MODELS` | `coder` |
| No code | `ENABLE_CODE_EXECUTION`, `ENABLE_CODE_INTERPRETER`, `ENABLE_PLUGINS` (tools, functions, tool servers) | `false` |
| Off | `ENABLE_DIRECT_CONNECTIONS`, `ENABLE_COMMUNITY_SHARING`, `ENABLE_IMAGE_GENERATION`, `ENABLE_IMAGE_EDIT`, `ENABLE_AUTOMATIONS`, `ENABLE_MEMORIES` | `false` |
| No background calls | `ENABLE_TITLE_GENERATION`, `ENABLE_TAGS_GENERATION`, `ENABLE_FOLLOW_UP_GENERATION`, `ENABLE_AUTOCOMPLETE_GENERATION` | `false` |
| Offline | `OFFLINE_MODE` (no Hugging Face downloads), `ENABLE_VERSION_UPDATE_CHECK=false` | `true` |
| Telemetry | `SCARF_NO_ANALYTICS`, `DO_NOT_TRACK` / `ANONYMIZED_TELEMETRY` | `true` / `false` |
| Search | `ENABLE_WEB_SEARCH`, `WEB_SEARCH_ENGINE`, `SEARXNG_QUERY_URL`, `WEB_SEARCH_RESULT_COUNT` | `true`, `searxng`, `http://searxng:8080/search?q=<query>`, `3` |
| | `BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL`, `BYPASS_WEB_SEARCH_WEB_LOADER`, `BYPASS_EMBEDDING_AND_RETRIEVAL` | `true` |
| Config | `ENABLE_PERSISTENT_CONFIG` | `false` |

Renamed vars are common between releases (e.g. `ENABLE_RAG_WEB_SEARCH` → `ENABLE_WEB_SEARCH`):
re-check this table against the source on every upgrade. `smoke.sh` AC3 reads the result from
`/api/config`.

### Writable paths (read-only root filesystem)

| Pod | Path | Volume | Why |
|---|---|---|---|
| open-webui | `/app/backend/data` | PVC | SQLite, uploads, cache |
| open-webui | `/tmp` | emptyDir 256Mi | `HOME`, temp files |
| open-webui | `/app/backend/open_webui/static` | emptyDir 32Mi | startup copies the frontend's static files here |
| searxng | `/var/cache/searxng` | emptyDir 32Mi | the image's data path |
| searxng | `/tmp` | emptyDir 32Mi | temp files |

### Network (NetworkPolicies, on top of the `agents` default-deny)

| From | To | Port |
|---|---|---|
| `lab.ai/chat-client: "true"` pods in `agents` (oauth2-proxy, #82) | open-webui | 8080 |
| open-webui (labelled `lab.ai/gateway-chat-client: "true"`) | `lab-gateway` proxy in `platform`, listener `chat` | 8080 |
| open-webui | searxng | 8080 |
| searxng | public IPs: `0.0.0.0/0` except private, CGNAT, link-local, loopback | 443 |

Open WebUI has no internet egress. Whoever can connect to it can claim any email in the header,
which is why its ingress admits only chat clients. SearXNG's searches and Open WebUI's results
aren't traced at the gateway until search becomes an MCP tool (Phase 6, ADR 0018).

## Secrets

| Secret | Namespace | Keys | Created by |
|---|---|---|---|
| `open-webui` | agents | `secret-key` (signs Open WebUI's session JWTs) | owner, on the VM (#87) |
| `lab-gateway-chat-key` | agents (and `platform`, same value) | `key` (Open WebUI's key for listener `chat`) | owner, on the VM (#170) |

`check-secret.sh` (names only) fails with this pointer if it is missing: `install.sh` runs it
first in e2e, and `smoke.sh` on every deploy, since Flux applies regardless (#141 AC4).
Rotating it logs everyone out: `kubectl -n agents rollout restart deployment/open-webui` on the
VM. SearXNG needs no Secret. e2e uses a fake Secret in `e2e/`.

## Install

Deps: `platform/agentgateway` (and through it `infra/k3s`, `platform/observability`).
Flux applies it (#141, ADR 0021): Kustomization `open-webui` (`flux/sync.yaml`, `dependsOn`
agentgateway = `deps`) applies `manifests/` (NetworkPolicies, PVC, both Deployments and Services,
the SearXNG ConfigMap, whose hash suffix restarts SearXNG when settings change) with `wait: true`.
On the VM, `lab-root` applies it and its `install.sh` runs on k3d only. `install.sh` (e2e):

1. Apply `e2e/` (fake Secret, the smoke helper policies).
2. `check-secret.sh agents`.
3. Apply the Flux objects (`flux/e2e`) and wait until they are Ready at the pushed revision.

Re-running changes nothing. The PVC carries `kustomize.toolkit.fluxcd.io/prune: disabled` (#141
AC7): a commit that drops it doesn't delete the chat history; deleting it by hand does.

## Verify

`smoke.sh` (one check per AC of #88). API calls run from a `lab.ai/chat-client=true` probe and
sign in with `X-Forwarded-Email: owner@lab.xmunoz.dev`. On the VM that is your account, so the
test chat it creates is deleted at the end.

- AC1: Available, the pinned image, port 8080, Service, the Secret ref, `/api/config` version.
- AC2: env (Ollama off, one OpenAI URL); `/api/models` is exactly `coder fast judge`, default
  `coder`. A `stream:false` chat on `fast` gets the mock's reply (e2e) or a real one (VM). e2e
  finds the gateway trace in Jaeger by Open WebUI's pod IP.
- AC3: `/api/config` features off/on, plus the env for offline, telemetry and search.
- AC4: without the header, sign-in is 400 and the API is 401. With it, the admin gets a session.
  e2e: a second user is `pending` and gets 401. A token under another user's header gets 401.
- AC5: PVC and `Recreate`; a chat survives `rollout restart` (brief downtime on the VM).
- AC6, AC9: hardening fields, Secret refs and emptyDirs of both pods; SearXNG answers JSON.
- AC7: `nc`/python connects from the pods, each with a control: the gateway and SearXNG are
  reachable from Open WebUI, and the node, API server, collector, identity and the internet are not.
  SearXNG reaches public 443 but not a private pod IP (e2e), the node or the gateway. Unlabelled
  pods can't reach either app.
- AC8: one search, `POST /api/v1/retrieval/process/web/search`, returns URLs. Required on the VM;
  in e2e CI runners have internet (real URLs), and without internet "No results found" proves the wiring.

## Resources

| Container | Requests | Limits | Measured |
|---|---|---|---|
| open-webui | 100m / 384Mi | 1 / 640Mi | ~300Mi after 6 chats (Docker, slim), 299Mi on k3d. Measure on the VM. |
| searxng | 50m / 160Mi | 500m / 256Mi | ~112Mi idle (Docker), 120Mi on k3d. Measure on the VM. |

Both fit the `agents` quota (1.5Gi) next to oauth2-proxy (#82).
