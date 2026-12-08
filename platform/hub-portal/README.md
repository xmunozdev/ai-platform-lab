# hub-portal

Owner-only admin site for the hub at `hub.lab.xmunoz.dev` (ADR 0029; like an internal developer
portal or Azure AI Foundry's views over Git-managed config). Read-only: changes go through PRs.
Own namespace `portal`, apart from platform and agents. Deps: `public-gateway`, `kagent-crds`.

- One pod: oauth2-proxy v7.15.6 (realm `lab-admin`, client `hub-portal`, PKCE S256; as
  `platform/oauth2-proxy`) on 4180, the app on 127.0.0.1:8000 behind it. The app trusts
  `X-Forwarded-Email` because nothing else reaches that port; Bearer tokens are never a session.
- App: Python 3.13, Starlette + Jinja2, Pico.css 2.1.1 fetched at build by checksum (`app/`).
  Pages: `/` agents (kagent Agents and ModelConfigs, catalog tools, identity, the gateway's agent
  budget), `/mcp` catalog servers and tools by role, `/costs` tokens and cost per caller and model
  alias over 1 and 7 days.
- Costs: `sum by (caller, alias, gen_ai_token_type) (increase(agentgateway_gen_ai_client_token_usage_sum[1d|7d]))`
  on Grafana Cloud's Prometheus API, from the server only (the token never reaches the browser).
  `caller` and `alias` are the gateway's labels (`platform/agentgateway`, ADR 0014): `agent-<name>`,
  a user's pseudonymous `sub` or `unknown` (listener chat); `platform/<alias>`. Prices:
  `manifests/prices.json` (USD per 1M input/output tokens per alias); an alias missing there shows
  "no price", never 0.
- Catalog: `manifests/catalog.json`, written by `catalog/mcp.py` (never by hand); a change rolls
  the pod.
- RBAC: get/list Agents and ModelConfigs in `agents`, get `lab-gateway-agent-budget` in
  `platform`. Nothing else, no writes.
- Network: ingress only from the public-gateway proxy; egress Keycloak, the API server (6443) and
  public :443 (Grafana Cloud).
- e2e: a stand-in Agent + ModelConfig (no kagent controller), fake Secrets, a Prometheus API
  stand-in with fixed series (`e2e/prometheus-mock.yaml`); app logic is unit tested in the image
  build, the smoke proves login, pages, costs and boundaries.

## Image

`ghcr.io/xmunozdev/hub-portal:<tag>[@<digest>]`, pinned in `manifests/hub-portal.yaml`. Workflow
`hub-portal-image` pushes the tag from `main` (never overwrites one). Changing `app/`: bump the
tag and drop the digest; a follow-up PR pins the digest from the job summary.

## Gotchas

- Costs read `agentgateway_gen_ai_client_token_usage_sum` as Grafana Cloud names it after OTLP; e2e
  uses a stand-in. After a gateway or collector upgrade, run the README query in Grafana Explore once.
- A redirect from the Grafana URL is an error (urllib would resend the credentials).

- The GHCR package must be public (no pull Secret), else `ImagePullBackOff` and Kustomization
  `hub-portal` not Ready.
- The VM's realm `lab-admin` was imported before client `hub-portal`: create it in the console too.

**Secret** (owner, ns `portal`): `hub-portal-oauth`, keys `client-secret` (= `identity/keycloak-hub-portal`),
`cookie-secret` (32 bytes). After rotation: restart the Deployment.
`hub-portal-grafana` (optional; without it `/costs` says so), keys `url` (the stack's Prometheus
query endpoint, ending `/api/prom`), `username` (its instance ID), `password` (a Cloud access
policy token `glc_…` with scope `metrics:read`; a stack service-account token `glsa_…` gets
"invalid token"). Read per request: no restart.

Docs: https://oauth2-proxy.github.io/oauth2-proxy/configuration/providers/keycloak_oidc (7.15) ·
https://www.starlette.io/ · https://picocss.com/docs/classless
