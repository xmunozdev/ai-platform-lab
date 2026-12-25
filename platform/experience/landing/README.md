# Landing page (`lab.xmunoz.dev`)

The lab's public home (ADR 0034): every site with its link, what it is, its enterprise equivalent
and who can open it, and each contoso user with their roles and the sites and MCP tools those
roles open. Like an intranet apps page. On top, a walkthrough of one invented question as Marta and as Ana
(`walkthrough.py`). One static page, no script; no login. Deps: `platform/edge/public-gateway`.

## Keeping it updated

`manifests/index.html` is generated, never edited:

```bash
python3 platform/experience/landing/gen.py
```

Sources: `sites.yaml` (hand-edited: the sites and their access), realm `contoso`'s people and roles
(`platform/identity/keycloak/manifests/realms/contoso.json`), the MCP catalog (`platform/catalog/`) and, for the
walkthrough, contoso-hr's own filter over the fake HR data.
`scripts/check.sh` (unit tests, `test_gen.py`) fails when the page is stale, when a public-gateway
HTTPRoute serves a hostname `sites.yaml` doesn't list, or when a site names an unknown role. A new
public site: add its route, its entry in `sites.yaml`, re-run the generator.

## How it runs

nginx (unprivileged, read-only root FS) in `portal` serves `GET`/`HEAD /` only: other methods → 405,
other paths → 404, strict CSP. Ingress only from the public-gateway proxy; no egress. The page is
a ConfigMap (a change rolls the pod). public-gateway's certificate includes `lab.xmunoz.dev`.

## Gotchas

- Access shown is what Git grants, not live state (a role added in the console isn't shown).
- The hub portal's role forms run `gen.py` from the portal's image: a change to `gen.py`, `walkthrough.py` or contoso-hr's `hr.py` that
  changes the page needs a new hub-portal tag, else those forms refuse.

## Owner values

DNS A record `lab.xmunoz.dev` → the VM. The Grafana Cloud stack URL is in `sites.yaml` (public
on the page anyway).
