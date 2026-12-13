# Landing page (`lab.xmunoz.dev`)

The lab's public home (ADR 0034): every site with its link, what it is, its enterprise equivalent
and who can open it, and each contoso user with their roles and the sites and MCP tools those
roles open. Like an intranet apps page. One static page; no login. Deps: `platform/public-gateway`.

## Keeping it updated

`manifests/index.html` is generated, never edited:

```bash
python3 platform/landing/gen.py
```

Sources: `sites.yaml` (hand-edited: the sites and their access), realm `contoso`'s people and roles
(`platform/keycloak/manifests/realms/contoso.json`) and the MCP catalog (`catalog/mcp/*.yaml`).
`scripts/check.sh` (self-tests, `test_gen.py`) fails when the page is stale, when a public-gateway
HTTPRoute serves a hostname `sites.yaml` doesn't list, or when a site names an unknown role. A new
public site: add its route, its entry in `sites.yaml`, re-run the generator.

## How it runs

nginx (unprivileged, read-only root FS) in `portal` serves `GET`/`HEAD /` only: other methods → 405,
other paths → 404, strict CSP. Ingress only from the public-gateway proxy; no egress. The page is
a ConfigMap (a change rolls the pod). public-gateway's certificate includes `lab.xmunoz.dev`.

## Gotchas

- `${grafanaUrl}` is the only Flux substitution in the page; any other `${` in it fails the
  self-tests (Flux would try to substitute it).
- Access shown is what Git grants, not live state (a role added in the console isn't shown).

## Owner values

DNS A record `lab.xmunoz.dev` → the VM, and ConfigMap `flux-system/lab-settings` key `grafanaUrl`
(the Grafana Cloud stack URL, `https://…`). Without the key the Kustomization isn't Ready.
