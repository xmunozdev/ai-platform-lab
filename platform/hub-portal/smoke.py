#!/usr/bin/env python3
"""Hub portal at hub.lab (ADR 0029): only a lab-admin login (password + TOTP) gets a page; the
owner sees the cluster's Agents with their model alias and the gateway's agent budget, and the MCP
catalog by role (an agent's tools and identity: unit tests in the image build); a realm-contoso token or a forged X-Forwarded-Email gets the login, never a page;
the portal's ServiceAccount reads but can't change anything; only the public edge reaches the pod,
and the pod reaches public :443 only, never a private IP.
The costs page prices Grafana's token usage per caller and model alias from the price table, shows
"no price" for an alias missing from it, and never sends the Grafana read token to the browser.
The browser is a hostNetwork curl pod on the public path; the login uses a throwaway lab-admin user.
The Agent is a stand-in (e2e/agent.yaml, no kagent controller); Grafana Cloud is a Prometheus API
stand-in with fixed series (e2e/prometheus-mock.yaml, e2e/prom-*.json)."""
import base64, html, json, os, re, secrets, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import AUTH, HUB, Browser, Contoso, Smoke

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..", "..")
LOGIN = f"https://{AUTH}/realms/lab-admin/protocol/openid-connect/auth?"
USER, EMAIL = "smoke-hub", "smoke-hub@contoso.example"
SA = "system:serviceaccount:portal:hub-portal"
s = Smoke("platform/hub-portal")

br = Browser(s, "smoke-hub-node")
ct = Contoso(s, "hub")
ctl = s.probe("portal", "smoke-hub-ctl", {"smoke-role": "egress-control"})  # its egress allows the portal (e2e/)
# The public-gateway proxy's policy label, without the ones its Service selects.
edge = s.probe("platform", "smoke-hub-edge", {"gateway.networking.k8s.io/gateway-name": "public-gateway"})
reader = s.probe("portal", "smoke-hub-reader", {"lab.ai/public-egress": "true"})  # the portal's egress to Grafana
target = s.probe("portal", "smoke-hub-target", {"smoke-role": "egress-target"}, cmd=("httpd", "-f", "-p", "443", "-h", "/tmp"),
                 pod_security={"sysctls": [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]})
s.ready(ctl, edge, reader, target)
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

# ---------------------------------------------------------------- costs
def load(*path):
    with open(os.path.join(HERE, *path)) as f:
        return json.load(f)


def cells(body, row_id):
    """Text of the <td>s of the row with this id ([] if absent)."""
    m = re.search(rf'<tr id="{re.escape(row_id)}">(.*?)</tr>', body, re.S)
    return [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", m.group(1), re.S)] if m else []


prices = load("manifests", "prices.json")["aliases"]
series = {w: load("e2e", f"prom-{w}.json")["data"]["result"] for w in ("1d", "7d")}
want, total = {}, {w: 0.0 for w in series}  # (caller, alias) -> [input, output, cost] per window
for w, samples in series.items():
    for x in samples:
        m = x["metric"]
        key = (m["caller"], m["alias"].rpartition("/")[2])
        row = want.setdefault(key, {v: [0, 0] for v in series})
        row[w][0 if m["gen_ai_token_type"] == "input" else 1] += int(x["value"][1])
for (who, alias), row in want.items():
    for w, (i, o) in row.items():
        p = prices.get(alias)
        cost = None if p is None else (i * p["input"] + o * p["output"]) / 1e6
        total[w] += cost or 0
        row[w] = [str(i), str(o), "no price" if cost is None else f"{cost:.4f}"]
row_id = lambda who, alias: (f"cost-agent-{who.removeprefix('agent-')}-{alias}" if who.startswith("agent-")
                             else f"cost-user-{who}-{alias}")
costs = br.get("user", f"https://{HUB}/costs") if step == "home" else None
body = costs.body if costs else ""
priced = {k: v for k, v in want.items() if all(c[2] != "no price" for c in v.values())}
wrong = [k for k, v in priced.items() if cells(body, row_id(*k))[1:] != [k[1], *v["1d"], *v["7d"]]]
tot = {w: (re.search(rf'id="total-{w}">([0-9.]+)', body) or [None, ""])[1] for w in series}
kinds = {k[0].startswith("agent-") for k in priced}
s.check("the costs page shows the jira-digest agent's and a user's tokens and cost per model alias over 1 and 7 days, "
        "and the totals, as Grafana's series and the price table give them",
        costs is not None and costs.st == 200 and priced and kinds == {True, False} and not wrong
        and tot == {w: f"{v:.4f}" for w, v in total.items()},
        f"{costs.brief() if costs else 'no session'}; wrong rows {wrong}, totals {tot}")
unpriced = [k for k in want if k not in priced]
s.check("an alias missing from the price table shows \"no price\", not a cost of 0",
        unpriced and all(cells(body, row_id(*k))[1:] == [k[1], *want[k]["1d"], *want[k]["7d"]] for k in unpriced),
        f"rows {[cells(body, row_id(*k)) for k in unpriced]}")
# The mock answers only the Secret's credentials, so data on the page means the portal sent them.
sec = {k: s.secret("portal", "hub-portal-grafana", k) for k in ("username", "password")}
basic = base64.b64encode(f"{sec['username']}:{sec['password']}".encode()).decode()
seen = [r.raw for r in (page, mcp, costs) if r is not None]
s.denial("the Grafana read token never reaches the browser (headers or body of any page)",
         control=bool(priced) and not wrong and len(seen) == 3,
         blocked=bool(sec["password"]) and not any(sec["password"] in x or basic in x for x in seen),
         control_why="the costs page has no data from Grafana")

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
s.internet("the portal's egress label reaches public 1.1.1.1:443 (Grafana Cloud)", s.tcp(reader, "1.1.1.1", 443))
tip = s.out("-n", "portal", "get", "pod", "smoke-hub-target", "-o", "jsonpath={.status.podIP}")
s.denial("the portal's public egress can't reach a private pod IP on 443", control=bool(tip) and s.tcp(ctl, tip, 443),
         blocked=not s.tcp(reader, tip, 443), control_why="the target isn't reachable from the control pod")
s.flux_ready()
s.done()
