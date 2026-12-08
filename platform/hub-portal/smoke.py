#!/usr/bin/env python3
"""Hub portal at hub.lab (ADR 0029): only a lab-admin login (password + TOTP) gets a page; the
owner sees the cluster's Agents with their model alias and the gateway's agent budget, and the MCP
catalog by role (an agent's tools and identity: unit tests in the image build); a realm-contoso token or a forged X-Forwarded-Email gets the login, never a page;
the portal's ServiceAccount reads but can't change anything; only the public edge reaches the pod.
The browser is a hostNetwork curl pod on the public path; the login uses a throwaway lab-admin user.
The Agent is a stand-in (e2e/agent.yaml, no kagent controller)."""
import json, os, secrets, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import AUTH, HUB, Browser, Contoso, Smoke

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
LOGIN = f"https://{AUTH}/realms/lab-admin/protocol/openid-connect/auth?"
USER, EMAIL = "smoke-hub", "smoke-hub@contoso.example"
SA = "system:serviceaccount:portal:hub-portal"
s = Smoke("platform/hub-portal")

br = Browser(s, "smoke-hub-node")
ct = Contoso(s, "hub")
ctl = s.probe("portal", "smoke-hub-ctl", {"smoke-role": "egress-control"})  # its egress allows the portal (e2e/)
# The public-gateway proxy's policy label, without the ones its Service selects.
edge = s.probe("platform", "smoke-hub-edge", {"gateway.networking.k8s.io/gateway-name": "public-gateway"})
s.ready(ctl, edge)
if not br.start():
    s.bad("the public entry has a LoadBalancer IP and a certificate chain", f"LB '{br.lb}'")

# ---------------------------------------------------------------- the owner's pages
pw = f"Smoke-{secrets.token_hex(12)}"
br.user("delete", USER)  # left by a killed run
step, page = "", None
if br.user("create", USER, EMAIL, pw):
    s.on_exit(lambda: br.user("delete", USER))
    step, _, _, page = br.login("user", USER, pw, host=HUB, title="<title>Agents · Hub portal")
want = ['id="agent-smoke-hub-agent"', "<dd>fast</dd>", "MCP requests per minute", "model tokens, refilled by"]
missing = [w for w in want if page is None or w not in page.body]
s.check("a lab-admin user logs in (password + TOTP) and sees the cluster's Agent with its model alias, and the "
        "gateway's live agent budget", step == "home" and not missing,
        f"stopped after '{step}', missing {missing}")
roles = json.loads(subprocess.run([sys.executable, os.path.join(ROOT, "catalog", "mcp.py"), "--roles"],
                                  capture_output=True, text=True).stdout or "{}")
mcp = br.get("user", f"https://{HUB}/mcp") if step == "home" else None
absent = [t for t, r in roles.items() if mcp is None or f"<td><code>{t}</code></td><td>{', '.join(r)}</td>" not in mcp.body]
s.check("the MCP page lists every catalog tool with the roles allowed to call it", roles and not absent,
        f"missing {absent[:5]}" if mcp else "no session")

# ---------------------------------------------------------------- no session, no page
ct_ok = ct.start()
tok = ct.token() if ct_ok else ""
r = br.get("anon", "-H", f"Authorization: Bearer {tok}", f"https://{HUB}/")
s.denial("a realm-contoso user's token gets lab-admin's login, never a page", control=step == "home" and bool(tok),
         blocked=r.st == 302 and r.loc.startswith(LOGIN) and r.query.get("client_id") == "hub-portal", why=r.brief(),
         control_why="the lab-admin login or Marta's token failed")
# With a session, the user is the session's: a client's own X-Forwarded-Email is replaced.
r = br.get("user", "-H", "X-Forwarded-Email: someone-else@contoso.example", f"https://{HUB}/") if step == "home" else None
s.check("a forged X-Forwarded-Email doesn't change who the portal shows as signed in",
        r is not None and r.st == 200 and f"<small>{EMAIL}</small>" in r.body and "someone-else" not in r.body,
        r.brief() if r else "no session")

# ---------------------------------------------------------------- read-only, edge-only
rc_get, _ = s.k("--as", SA, "-n", "agents", "get", "agent", "smoke-hub-agent", "-o", "name")
rc_del, out = s.k("--as", SA, "-n", "agents", "delete", "agent", "smoke-hub-agent", "--dry-run=server")
s.denial("the portal's ServiceAccount can read Agents but not delete one", control=rc_get == 0,
         blocked=rc_del != 0 and "forbidden" in out.lower(), why=out[-200:])
up = s.tcp(edge, "hub-portal.portal.svc.cluster.local", 4180)
s.denial("only the public-gateway proxy reaches the portal: its ingress rejects a pod whose egress allows it",
         control=up, blocked=not s.tcp(ctl, "hub-portal", 4180), control_why="the public-gateway proxy can't either")
s.flux_ready()
s.done()
