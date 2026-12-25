#!/usr/bin/env python3
"""The public landing page (lab.xmunoz.dev) from the repo: platform/experience/landing/sites.yaml, realm
contoso's people and roles, the MCP catalog and, for the walkthrough (walkthrough.py), the fake HR data.

    python3 platform/experience/landing/gen.py          # write manifests/index.html
    python3 platform/experience/landing/gen.py --check  # exit 1 if it is stale or a public hostname has no site
"""
import html
import json
import base64
import pathlib
import sys
from urllib.parse import urlsplit

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent.parent  # in the hub portal's image: /, never read
HERE = ROOT / "platform/experience/landing"
OUT = HERE / "manifests/index.html"
ICON = "platform/experience/hub-portal/app/static/favicon.svg"  # the one icon: hub portal tab icon, landing tab icon and title mark
REALM = "platform/identity/keycloak/manifests/realms/contoso.json"  # slice-ok: a generator; the page lists the realm's people
sys.path.insert(0, str(ROOT / "platform/catalog"))
sys.path.insert(0, str(HERE))
import mcp  # noqa: E402
import walkthrough  # noqa: E402


class SiteError(Exception):
    pass


def load_sites(root=ROOT):
    sites = yaml.safe_load((root / "platform/experience/landing/sites.yaml").read_text())["sites"]
    for s in sites:
        if set(s) != {"name", "url", "about", "enterprise", "access"}:
            raise SiteError(f"sites.yaml: {s.get('name')!r}: keys must be name, url, about, enterprise, access")
        if len(s["access"]) != 1 or not set(s["access"]) <= {"public", "roles", "who"}:
            raise SiteError(f"sites.yaml: {s['name']}: access is one of public, roles, who")
    return sites


GROUPS = {"employee": "Every Contoso employee", "hr": "Human resources", "finance": "Finance",
          "manager": "Has direct reports (Luis manages Marta)", "developer": "May use the contoso-coder agent"}  # the realm's groups


def people(root=ROOT):
    """[(username, [role, ...])] of realm contoso's people (no service accounts), and {role: description}.
    A person's roles are their groups plus the realm roles they hold (platform-admin)."""
    realm = json.loads((root / REALM).read_text())
    users = [(u["username"], sorted({g.strip("/") for g in u.get("groups", [])} | set(u.get("realmRoles", []))))
             for u in realm["users"] if "serviceAccountClientId" not in u]
    return users, {**{g["name"]: GROUPS.get(g["name"], "") for g in realm["groups"]},
                   **{r["name"]: r.get("description", "") for r in realm["roles"]["realm"]}}


def public_hosts(root=ROOT):
    """Hostnames served by public-gateway's HTTPRoutes in the components' manifests."""
    hosts = set()
    # slice-ok: a generator; every public host the repo's routes declare
    for f in sorted(f for top in ("platform", "tenants") for f in root.glob(f"{top}/**/manifests/**/*.yaml")):
        for doc in yaml.safe_load_all(f.read_text()):
            if isinstance(doc, dict) and doc.get("kind") == "HTTPRoute" and any(
                    p.get("name") == "public-gateway" for p in doc.get("spec", {}).get("parentRefs", [])):
                hosts.update(doc["spec"].get("hostnames", []))
    return hosts


def problems(root=ROOT):
    """What makes the sites list wrong: unknown roles, public hostnames without a site."""
    sites, (_, roles) = load_sites(root), people(root)
    out = [f"sites.yaml: {s['name']}: unknown role {r!r}" for s in sites for r in s["access"].get("roles", [])
           if r not in roles]
    listed = {urlsplit(s["url"]).hostname for s in sites}
    out += [f"public hostname {h} has no site in platform/experience/landing/sites.yaml" for h in sorted(public_hosts(root) - listed)]
    return out


def opens(access, user_roles):
    return access.get("public") or bool(set(access.get("roles", [])) & set(user_roles))


def who(access):
    if access.get("public"):
        return "Anyone"
    if "roles" in access:
        return "Contoso users with role " + " or ".join(f"<code>{html.escape(r)}</code>" for r in access["roles"])
    return html.escape(access["who"])


def page(root=ROOT):
    sites, (users, roles) = load_sites(root), people(root)
    tools = mcp.own_tools(mcp.load_all(root))
    e = html.escape
    rows = "\n".join(
        f'<tr><td><a href="{e(s["url"])}">{e(s["name"])}</a><br><small>{e(urlsplit(s["url"]).hostname or "Grafana Cloud")}'
        f'</small></td><td data-l="What it is">{e(s["about"])}</td><td data-l="Enterprise equivalent">{e(s["enterprise"])}</td>'
        f'<td data-l="Who can open it">{who(s["access"])}</td></tr>'
        for s in sites)
    people_rows = "\n".join(
        f"<tr><td><code>{e(u)}</code></td><td data-l=\"Roles\">{', '.join(f'<code>{e(r)}</code>' for r in rs)}</td>"
        f"<td data-l=\"Sites\">{', '.join(e(s['name']) for s in sites if opens(s['access'], rs) and not s['access'].get('public')) or '-'}</td>"
        f"<td data-l=\"MCP tools\">{', '.join(f'<code>{e(t['name'])}</code>' for t in tools if set(t['roles']) & set(rs)) or '-'}</td></tr>"
        for u, rs in users)
    role_rows = "\n".join(f"<tr><td><code>{e(r)}</code></td><td>{e(d)}</td></tr>"
                          for r, d in roles.items() if not r.startswith("agent-"))
    icon = "data:image/svg+xml;base64," + base64.b64encode((root / ICON).read_bytes()).decode()
    # slice-ok: the page names its sources
    return f"""<!doctype html>
<!-- Generated by platform/experience/landing/gen.py from sites.yaml, realm contoso and the MCP catalog: do not edit. -->
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Platform Lab</title>
<link rel="icon" href="{icon}" type="image/svg+xml">
<style>
:root{{--bg:#f6f7fb;--card:#fff;--head:#fbfbfe;--fg:#1d1d2b;--muted:#5b6072;--line:#e6e8f0;--link:#4f46e5;--pill:#eef0ff;--pill-fg:#3730a3}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0f1020;--card:#171831;--head:#1c1d3a;--fg:#e8e9f3;--muted:#a6adbb;--line:#2a2c4d;--link:#a5b4fc;--pill:#262840;--pill-fg:#c7d2fe}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 Inter,system-ui,"Segoe UI",sans-serif}}
main{{max-width:1040px;margin:0 auto;padding:40px 20px 56px}}
.hero{{display:flex;align-items:center;gap:16px;margin-bottom:8px}}
.mark{{width:48px;height:48px;flex:none}}
h1{{margin:0;font-size:30px;letter-spacing:-.02em}}
h2{{margin:36px 0 4px;font-size:19px;letter-spacing:-.01em}}
p,small{{color:var(--muted)}} .lead{{max-width:720px;margin:0 0 8px;font-size:16px}}
a{{color:var(--link);font-weight:600;text-decoration:none}} a:hover{{text-decoration:underline}}
.wrap{{overflow-x:auto;margin:12px 0 8px;background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:0 1px 2px rgb(16 24 40/.05)}}
table{{border-collapse:collapse;width:100%}}
th,td{{text-align:left;vertical-align:top;padding:10px 14px;border-bottom:1px solid var(--line)}}
tr:last-child td{{border-bottom:0}}
th{{background:var(--head);color:var(--muted);font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.04em}}
code{{font-size:12.5px;padding:1px 7px;border-radius:999px;background:var(--pill);color:var(--pill-fg);overflow-wrap:anywhere;white-space:nowrap}}
@media (max-width:700px){{thead{{display:none}} table,tbody,tr,td{{display:block}}
tr{{border-bottom:1px solid var(--line);padding:8px 0}} td{{border:0;padding:3px 14px}}
td[data-l]::before{{content:attr(data-l);display:block;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}}}}{walkthrough.CSS}</style></head><body><main>
<div class="hero"><img class="mark" src="{icon}" alt="">
<h1>AI Platform Lab</h1></div>
<p class="lead">A small enterprise AI platform on one VM, for learning: gateway, identity, MCP tools, agents,
observability. Contoso is a fake company; its users and data are made up.</p>
{walkthrough.section(users, tools, root)}
<h2>Sites</h2>
<div class="wrap"><table><thead><tr><th>Site</th><th>What it is</th><th>Enterprise equivalent</th><th>Who can open it</th></tr></thead>
<tbody>
{rows}
</tbody></table></div>
<h2>Contoso users</h2>
<p>Realm <code>contoso</code> on auth.lab. What each user can open follows from their roles.</p>
<div class="wrap"><table><thead><tr><th>User</th><th>Roles</th><th>Sites</th><th>MCP tools</th></tr></thead>
<tbody>
{people_rows}
</tbody></table></div>
<h2>Roles</h2>
<div class="wrap"><table><thead><tr><th>Role</th><th>Meaning</th></tr></thead>
<tbody>
{role_rows}
</tbody></table></div>
</main></body></html>
"""


def main(argv):
    try:
        errs, text = problems(), page()
    except (SiteError, mcp.CatalogError, KeyError, ValueError) as err:
        print(err, file=sys.stderr)
        return 1
    if "--check" in argv:
        if not OUT.exists() or OUT.read_text() != text:
            errs.append("platform/experience/landing/manifests/index.html is stale: run python3 platform/experience/landing/gen.py")
    else:
        OUT.write_text(text)
    for err in errs:
        print(err, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
