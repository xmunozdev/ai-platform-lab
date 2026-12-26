#!/usr/bin/env python3
"""Hub portal at hub.lab (ADR 0029): only a lab-admin login (password + TOTP) gets a page; the
owner sees the cluster's Agents with their model alias and the gateway's agent budget, and the MCP
catalog by role (an agent's tools and identity: unit tests in the image build), a skills page with the agents using each (a skill form opens a PR; an unknown tool opens none), and a catalog file
from main with each line explained (any file the catalog doesn't name: 404); a realm-contoso token or a forged X-Forwarded-Email gets the login, never a page;
the portal's ServiceAccount reads but can't change anything; only the public edge reaches the pod,
and the pod reaches public :443 only, never a private IP.
The costs page prices Grafana's token usage per caller and model alias from the price table, shows
"no price" for an alias missing from it, and never sends the Grafana read token to the browser.
The activity page shows the gateway's audit records from Grafana Cloud Logs (Marta's allowed call
as allow, a decision filter run on the server) and never sends the logs credential to the browser.
The PRs page lists only portal/ PRs with each check and opens one with its diff; the GitHub App's
key and tokens stay on the server. A budget form post opens one PR with one file and the portal
user; so does a user's budget override; a new platform role opens one (a tool the catalog lacks opens none); an unknown role, an unknown username or a post from another
origin opens none (role and budget edits, catalog outputs: unit tests). The status page shows the
portal's own Flux Kustomization Ready and main's vm-smoke and Edge check, linked; the portal reads
Flux objects in flux-system but no Secret there.
The browser is a hostNetwork curl pod on the public path; the login uses a throwaway lab-admin user.
The Agent is a stand-in (e2e/agent.yaml, no kagent controller); Grafana Cloud and GitHub are API
stand-ins with fixed answers (e2e/api-mock.yaml, e2e/prom-*.json, e2e/loki-*.json, e2e/gh-*.json);
the GitHub one serves this checkout's files as main and logs the writes it gets."""
import base64, html, json, os, re, secrets, subprocess, sys, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import AUTH, HUB, Browser, Contoso, Smoke

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..", "..", "..")
LOGIN = f"https://{AUTH}/realms/lab-admin/protocol/openid-connect/auth?"
USER, EMAIL = "smoke-hub", "smoke-hub@contoso.example"
SA = "system:serviceaccount:portal:hub-portal"
s = Smoke("platform/experience/hub-portal")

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
    step, _, cb, page = br.login("user", USER, pw, host=HUB, title="<title>Agents · Hub portal")
got = cb.cookie_check(r"__Host-oauth2_proxy(_\d+)?=", 43200) if step == "home" else f"no login (stopped after '{step}')"
s.check("hub.lab's session cookie is host-only (__Host-, no Domain), Secure, HttpOnly, SameSite=Lax",
        got == "ok", got)
want = ['id="agent-smoke-hub-agent"', "<dd>fast</dd>", "MCP requests per minute", "model tokens, refilled by",
        "<dt>Purpose</dt>", "<dt>Risk · oversight</dt>", "<dt>Reviewed</dt>",
        'id="agent-contoso-assistant"', "OpenCode: <code>lab/contoso-coder</code>"]
missing = [w for w in want if page is None or w not in page.body]
live = page is not None and re.search(r'id="agent-contoso-assistant".*?<dt>Live state</dt><dd>(\d+/\d+ ready|no Deployment in agents)</dd>',
                                      page.body, re.S)
missing += [] if live else ["contoso-assistant's live state (Deployments readable)"]
s.check("a lab-admin user logs in (password + TOTP) and sees the catalog's hosted agents with their live state and "
        "where to use them, "
        "and the cluster's Agent with its model alias, its "
        "inventory fields (purpose, risk, oversight, reviewed) and the gateway's live agent budget", step == "home" and not missing,
        f"stopped after '{step}', missing {missing}")
roles = json.loads(subprocess.run([sys.executable, os.path.join(ROOT, "platform", "catalog", "mcp.py"), "--roles"],
                                  capture_output=True, text=True).stdout or "{}")
mcp = br.get("user", f"https://{HUB}/mcp") if step == "home" else None
absent = [t for t, r in roles.items() if mcp is None or not re.search(rf"<td><code>{t}</code>(<br><small>[^<]*</small>)?</td><td>{', '.join(r)}</td>", mcp.body)]
s.check("the MCP page lists every catalog tool with the roles allowed to call it", roles and not absent,
        f"missing {absent[:5]}" if mcp else "no session")

# ---------------------------------------------------------------- catalog files, explained
with open(os.path.join(ROOT, "platform", "catalog", "schema.yaml")) as f:
    after_doc = re.escape(re.search(r"^  tools\.afterApproval: (.*)$", f.read(), re.M)[1])
hr = br.get("user", f"https://{HUB}/mcp/contoso-hr/source") if step == "home" else None
shown = (hr is not None and hr.st == 200 and "<code>tenants/contoso/systems/contoso-hr/mcp-server.yaml</code>" in hr.body
         and re.search(r"afterApproval: true[^<]*</code></pre></td><td>(?:[^<]*afterApproval: )?" + after_doc, html.unescape(hr.body), re.S) is not None)
s.check("contoso-hr's catalog file shows from main with each line explained: a tool's afterApproval flag with its description",
        shown, hr.brief() if hr else "no session")
jd = br.get("user", f"https://{HUB}/agents/jira-digest/source") if step == "home" else None
s.check("jira-digest's Agent manifest shows from main, from its component's folder",
        jd is not None and jd.st == 200 and "<code>tenants/contoso/agents/jira-digest/manifests/agent.yaml</code>" in jd.body,
        jd.brief() if jd else "no session")
outside = [br.get("user", f"https://{HUB}{p}") for p in ("/mcp/agent-budget/source", "/agents/nobody/source")] \
    if step == "home" else []
s.denial("a file the catalog doesn't name can't be shown: 404", control=shown,
         blocked=outside and all(r is not None and r.st == 404 for r in outside),
         why=f"{[r.brief() if r else None for r in outside]}")

skills = br.get("user", f"https://{HUB}/skills") if step == "home" else None
card = re.search(r'<article id="skill-web-research">(.*?)</article>', skills.body, re.S) if skills and skills.st == 200 else None
s.check("the skills page lists web-research with the agents that use it (contoso-assistant, contoso-coder)",
        card is not None and all(f"<code>{a}</code>" in card[1] for a in ("contoso-assistant", "contoso-coder")),
        skills.brief() if skills else "no session")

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
for (_, alias), row in want.items():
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

# ---------------------------------------------------------------- activity (audit records)
def calls(body):
    """[(agent, sub, tool or model, decision)] of the activity page's rows."""
    rows = [cells(body, f"call-{i}") for i in range(1, len(re.findall(r'<tr id="call-\d+">', body)) + 1)]
    return [(c[1], c[2], c[3], c[4]) for c in rows if len(c) >= 5]


marta_call = next(x["stream"] for x in load("e2e", "loki-all.json")["data"]["result"] if x["stream"].get("tool"))
denied = [(x["stream"]["agent"], x["stream"]["sub"], f"model {x['stream']['agw_ai_original_model']}", "deny")
          for x in load("e2e", "loki-deny.json")["data"]["result"]]
act = br.get("user", f"https://{HUB}/activity") if step == "home" else None
only_deny = br.get("user", f"https://{HUB}/activity?decision=deny") if step == "home" else None
shown_calls = calls(act.body) if act else []
marta_row = (marta_call["agent"], marta_call["sub"], f"tool {marta_call['tool']}", "allow")
s.check("the activity page shows Marta's allowed tool call from the gateway's audit records as allow, linked to the "
        "Agent activity dashboard, and filtering on deny shows only denied calls",
        act is not None and act.st == 200 and marta_row in shown_calls
        and re.search(r'<a id="dashboard" href="https://[^"]+/d/lab-agent-activity"', act.body) and only_deny is not None and calls(only_deny.body) == denied,
        f"{act.brief() if act else 'no session'}; rows {shown_calls}, deny {calls(only_deny.body) if only_deny else None}")
logs_user = s.secret("portal", "hub-portal-grafana", "logs_username")
logs_basic = base64.b64encode(f"{logs_user}:{sec['password']}".encode()).decode()
s.denial("the Grafana Logs credential never reaches the browser (headers or body of the activity page)",
         control=marta_row in shown_calls,
         blocked=bool(sec["password"]) and act is not None and only_deny is not None
         and not any(sec["password"] in x or logs_basic in x for x in (act.raw, only_deny.raw)),
         control_why="the activity page has no records from Grafana Logs")

# ---------------------------------------------------------------- portal PRs
pulls = load("e2e", "gh-pulls.json")
ours = [p for p in pulls if p["head"]["ref"].startswith("portal/") and p["state"] == "open"]
prs = br.get("user", f"https://{HUB}/prs") if step == "home" else None
pbody = prs.body if prs else ""
want_rows = {p["number"]: [p["title"], "owner@lab.example", "open",
                           *[next(c["conclusion"] for c in load("e2e", f"gh-checks-{p['head']['sha']}.json")["check_runs"]
                                  if c["name"] == n) for n in ("check", "e2e", "guard")]] for p in ours}
got_rows = {n: cells(pbody, f"pr-{n}")[1:] for n in want_rows}
others = [p["number"] for p in pulls if p not in ours and f'id="pr-{p["number"]}"' in pbody]
states = {r[4] for r in want_rows.values()}
s.check("the PRs page lists the open portal/ PRs, a green and a red one, with the portal user and each check's "
        "result, and no other PR", prs is not None and prs.st == 200 and states == {"success", "failure"}
        and got_rows == want_rows and not others, f"{prs.brief() if prs else 'no session'}; rows {got_rows}, others {others}")
f = load("e2e", "gh-files-201.json")[0]
one = br.get("user", f"https://{HUB}/prs/201") if step == "home" else None
s.check("opening a portal PR shows its changed file and diff", one is not None and one.st == 200
        and f"<code>{f['filename']}</code>" in one.body and html.escape(f["patch"], quote=False) in one.body,
        one.brief() if one else "no session")
# The stand-in gives its token only for a JWT-shaped bearer (the RS256 signature is unit tested),
# and the repo only for that token: PR data on the page means the portal used the App flow.
key = s.secret("portal", "hub-portal-github", "private-key")
key_lines = [l for l in key.splitlines() if l and not l.startswith("-----")]
jwt_head = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
shown = [r.raw for r in (page, mcp, costs, prs, one) if r is not None]
s.denial("the GitHub App's private key, its JWT and the installation token never reach the browser",
         control=got_rows == want_rows and len(shown) == 5,
         blocked=bool(key_lines) and not any(any(l in x for l in key_lines) or "ghs_" in x or jwt_head in x for x in shown),
         control_why="the PRs page has no data from GitHub")

# ---------------------------------------------------------------- status
# Another smoke may have pushed a revision Flux is still bringing the portal's dependencies to.
s.k("-n", "flux-system", "wait", "kustomization/hub-portal", "--for=condition=Ready", "--timeout=300s", timeout=330)
st = br.get("user", f"https://{HUB}/status") if step == "home" else None
sbody = st.body if st else ""
own = cells(sbody, "flux-kustomization-hub-portal")
edge_run = next(r for r in load("e2e", "gh-runs-edge-check.json")["workflow_runs"] if r["conclusion"] != "skipped")
listed = (st is not None and st.st == 200 and own[:3] == ["Kustomization", "hub-portal", "True"] and own[3] not in ("", "-")
          and cells(sbody, "ci-vm-smoke")[:3] == ["vm-smoke", "success", "e2emain"]
          and cells(sbody, "ci-edge-check")[:3] == ["Edge check", "success", edge_run["head_sha"][:7]]
          and f'<a href="{edge_run["html_url"]}">Edge check</a>' in sbody)
s.check("the status page shows the portal's own Flux Kustomization Ready with its applied revision, and main's "
        "vm-smoke and the last Edge check that ran, each linked", listed,
        f"{st.brief() if st else 'no session'}; hub-portal {own}, vm-smoke {cells(sbody, 'ci-vm-smoke')}, "
        f"edge {cells(sbody, 'ci-edge-check')}")
rc_ks, _ = s.k("--as", SA, "-n", "flux-system", "get", "kustomizations.kustomize.toolkit.fluxcd.io", "-o", "name")
rc_sec, out = s.k("--as", SA, "-n", "flux-system", "get", "secrets", "-o", "name")
s.denial("the portal's identity lists Flux Kustomizations but can't read a Secret in flux-system", control=rc_ks == 0,
         blocked=rc_sec != 0 and "forbidden" in out.lower(), why=out[-200:])

# ---------------------------------------------------------------- change forms open PRs
def writes():
    """What the GitHub stand-in was asked to write: (uri tail, JSON body) per logged POST."""
    _, out, _ = s.k_split("-n", "portal", "logs", "deploy/api-mock", "--tail=-1")
    got = []
    for line in out.splitlines():
        try:
            l = json.loads(line) if line.startswith('{"method":"POST"') else None
            if l:
                got.append((l["uri"].rpartition("/")[2], json.loads(l["body"] or "{}")))
        except ValueError:
            got.append(("unparsed", {}))
    return got


def post(path, data, origin=f"https://{HUB}"):
    if step != "home":
        return None
    return br.get("user", "-H", f"Origin: {origin}", "--data", data, f"https://{HUB}{path}")


before = len(writes())
r = post("/budget", "tokens=123457")
new = writes()[before:]
trees = [b["tree"] for u, b in new if u == "trees"]
refs = [b.get("ref", "") for u, b in new if u == "refs"]
pulls = [b for u, b in new if u == "pulls"]
opened = (r is not None and r.st == 200 and 'id="opened"' in r.body and len(trees) == 1 and len(pulls) == 1
          and [e["path"] for e in trees[0]] == ["platform/ai-gateway/agentgateway/manifests/agent-budget.yaml"]
          and "{key: jwt.sub, tokens: 5145, burst: 118312, unit: Hours}" in trees[0][0]["content"]
          and refs == [f"refs/heads/{pulls[0]['head']}"] and pulls[0]["head"].startswith("portal/")
          and pulls[0]["base"] == "main"
          and f"Portal-User: {EMAIL}" in pulls[0]["body"])
s.check("changing the agents' daily token budget creates only a new portal/ branch and one PR from it that changes "
        "only the budget policy file and names the portal user", opened,
        f"{r.brief() if r else 'no session'}; writes {[(u, b.get('head', '')) for u, b in new]}")
users = br.get("user", f"https://{HUB}/users") if step == "home" else None
s.check("the users page lists the users' default daily budget and Luis's override from the live gateway policy",
        users is not None and users.st == 200 and 'id="user-default"' in users.body and 'value="20000"' in users.body
        and re.search(r'id="user-luis">.*?value="40000"', users.body, re.S) is not None,
        users.brief() if users else "no session")
with open(os.path.join(ROOT, "platform", "identity", "keycloak", "manifests", "realms", "contoso.json")) as f:
    marta = next(u for u in json.load(f)["users"] if u["username"] == "marta")
listed = users is not None and all(f'<span class="badge">{g.strip("/")}</span>' in (re.search(
    r'<tr id="person-marta">(.*?)</tr>', users.body, re.S) or [None, ""])[1] for g in marta["groups"])
s.check("the users page lists Marta with her groups (employee, developer) from the realm file on main", listed,
        users.brief() if users else "no session")
s.denial("the users page shows none of Marta's other realm fields: no email, name or password",
         control=listed, blocked=users is not None and not any(
             str(v) in users.body for v in (marta["email"], marta["firstName"], marta["lastName"],
                                            marta["credentials"][0]["value"])))
models = br.get("user", f"https://{HUB}/models") if step == "home" else None
fast = (re.search(r'<article id="alias-fast">(.*?)</article>', models.body, re.S) or [None, ""])[1] if models else ""
fp = prices["fast"]
s.check("the models page lists the fast alias's failover chain, each with its provider, and its price",
        models is not None and models.st == 200 and f'in {fp["input"]} · out {fp["output"]}' in fast
        and len(re.findall(r'<li id="alias-fast-\d+">.*?<span class="badge">\w+</span>', fast, re.S)) >= 2,
        models.brief() if models else "no session")
before = len(writes())
r = post("/user-budgets", "user=luis&tokens=48000")
new = writes()[before:]
trees = [b["tree"] for u, b in new if u == "trees"]
pulls = [b for u, b in new if u == "pulls"]
luis_pr = (r is not None and r.st == 200 and 'id="opened"' in r.body and len(trees) == 1 and len(pulls) == 1
           and [e["path"] for e in trees[0]] == ["platform/ai-gateway/agentgateway/manifests/agent-budget.yaml"]
           and "{key: jwt.sub, tokens: 2000, burst: 46000, unit: Hours}  # user luis" in trees[0][0]["content"]
           and pulls[0]["head"].startswith("portal/") and f"Portal-User: {EMAIL}" in pulls[0]["body"])
s.check("setting Luis's daily token budget opens one portal/ PR that changes only the budget policy file",
        luis_pr, f"{r.brief() if r else 'no session'}; writes {[(u, b.get('head', '')) for u, b in new]}")
before = len(writes())
r = post("/user-budgets", "user=nobody&tokens=48000")
s.denial("a budget for a username that isn't a contoso user is refused with a message and opens no PR", control=luis_pr,
         blocked=r is not None and r.st == 200 and 'id="refused"' in r.body and "unknown user" in r.body and not writes()[before:],
         why=r.brief() if r else "no session", control_why="a valid override for Luis opened no PR")
before = len(writes())
r = post("/tools/getJiraIssue/roles", "role=not-a-realm-role")
s.denial("an unknown role on a catalog tool is refused with a message and opens no PR", control=opened,
         blocked=r is not None and r.st == 200 and 'id="refused"' in r.body and "unknown role not-a-realm-role" in r.body and not writes()[before:],
         why=r.brief() if r else "no session", control_why="a valid budget change opened no PR")
before = len(writes())
r = post("/agents", "name=hr-helper&purpose=Answers+HR+questions&model=fast&role=hr-partner&cap=6&skills=absence-summary"
         "&tools=contoso-hr%3Aget_my_absences&agents=contoso-coder")
new = writes()[before:]
trees = [[e["path"] for e in b["tree"]] for u, b in new if u == "trees"]
built = (r is not None and r.st == 200 and 'id="opened"' in r.body and len(trees) == 1
         and {"tenants/contoso/agents/hr-helper.yaml", "platform/agent-runtime/hosted-agents/manifests/hr-helper/kustomization.yaml",
              "platform/identity/keycloak/manifests/realms/agents.json"} <= set(trees[0])
         and [b["head"] for u, b in new if u == "pulls"][0].startswith("portal/agent-hr-helper-"))
s.check("building hr-helper from catalog parts opens one portal/ PR with its agent file and its Keycloak client",
        built, f"{r.brief() if r else 'no session'}; files {trees}")
before = len(writes())
r = post("/agents", "name=gh-planner&purpose=Plans+GitHub+work&model=fast&role=developer&cap=4"
         "&tools=github%3Asearch_pull_requests&tools=web-search")
agent = [e["content"] for u, b in writes()[before:] if u == "trees" for e in b["tree"] if e["path"] == "tenants/contoso/agents/gh-planner.yaml"]
s.check("an agent built with GitHub tools gets the user's linked GitHub account",
        r is not None and r.st == 200 and len(agent) == 1 and "\nlinkedAccount: github\n" in agent[0],
        f"{r.brief() if r else 'no session'}; agent file written {len(agent)}")
before = len(writes())
r = post("/agents", "name=gh-helper&purpose=Reads+GitHub&model=fast&role=employee&cap=4&tools=github%3Aget_me")
s.denial("an agent with a tool its role can never call is refused with a message and opens no PR", control=built,
         blocked=r is not None and r.st == 200 and 'id="refused"' in r.body and "can never carry" in r.body and not writes()[before:],
         why=r.brief() if r else "no session", control_why="building hr-helper opened no PR")
before = len(writes())
r = post("/roles", "name=payroll-analyst&groups=finance&groups=developer&tools=get_salary_bands&agents=contoso-assistant")
new = writes()[before:]
trees = [{e["path"]: e.get("content", "") for e in b["tree"]} for u, b in new if u == "trees"]
role_pr = (r is not None and r.st == 200 and 'id="opened"' in r.body and len(trees) == 1
           and "  payroll-analyst:\n    groups: [finance, developer]\n    tools: [get_salary_bands]\n"
           in trees[0].get("tenants/contoso/roles.yaml", "")
           and "\ngroups: [employee, finance, developer]\n" in trees[0].get("tenants/contoso/agents/contoso-assistant.yaml", "") and not any(p.startswith("platform/identity/keycloak/") for p in trees[0])
           and re.search(r"<code>marta</code>.*<code>get_salary_bands</code>", trees[0].get("platform/experience/landing/manifests/index.html", ""))
           and [b["head"] for u, b in new if u == "pulls"][0].startswith("portal/role-payroll-analyst-"))
s.check("creating a platform role opens one portal/ PR with its roles.yaml block, its groups on the agent, the generated files and the landing page saying who gained the tool, no realm change",
        role_pr, f"{r.brief() if r else 'no session'}; files {[sorted(t) for t in trees]}")
before = len(writes())
r = post("/roles", "name=payroll-spy&groups=finance&tools=get_payroll_secrets")
s.denial("a role granting a tool the catalog lacks is refused with a message and opens no PR", control=role_pr,
         blocked=r is not None and r.st == 200 and 'id="refused"' in r.body and "unknown tool" in r.body and not writes()[before:],
         why=r.brief() if r else "no session", control_why="a valid role opened no PR")
s.check("the users page shows each person's groups and the platform roles they map to",
        users is not None and re.search(r'id="platform-marta">.*?<span class="badge">employee</span>', users.body, re.S) is not None
        and re.search(r'id="groups-marta">.*?<span class="badge">employee</span>', users.body, re.S) is not None,
        users.brief() if users else "no session")
before = len(writes())
r = post("/skills", "name=meeting-notes&description=Summarise+a+meeting&owner=ai-platform&tools=web-search"
         "&instructions=Write+short+notes.")
new = writes()[before:]
trees = [[e["path"] for e in b["tree"]] for u, b in new if u == "trees"]
skill_pr = (r is not None and r.st == 200 and 'id="opened"' in r.body and len(trees) == 1
            and sorted(trees[0]) == ["platform/catalog/README.md", "tenants/contoso/agents/inventory.yaml", "tenants/contoso/agents/skills/meeting-notes/SKILL.md"]
            and [b["head"] for u, b in new if u == "pulls"][0].startswith("portal/skill-meeting-notes-"))
s.check("adding a skill opens one portal/ PR with its SKILL.md, inventory line and regenerated catalog file",
        skill_pr, f"{r.brief() if r else 'no session'}; files {trees}")
before = len(writes())
r = post("/skills", "name=meeting-minutes&description=Minutes&owner=ai-platform&tools=web-search%3Anot-a-tool&instructions=Write.")
s.denial("a skill with an unknown tool is refused with a message and opens no PR", control=skill_pr,
         blocked=r is not None and r.st == 200 and 'id="refused"' in r.body and "unknown tool" in r.body and not writes()[before:],
         why=r.brief() if r else "no session", control_why="adding a valid skill opened no PR")
before = len(writes())
# What the form knows of a tool's parameters is all a person needs: each field with the example it shows.
r = br.get("user", f"https://{HUB}/workflows/new") if step == "home" else None
shown = re.search(r"data-takes='([^']*)'", r.body) if r else None
booking = json.loads(html.unescape(shown[1])).get("book_absence", []) if shown else []
LEAVE = [{"id": "approval", "kind": "approval", "target": "manager", "text": "Leave for {{requester}} from {{start}} to {{end}}"},
         {"id": "book", "kind": "tool", "target": "book_absence",
          "text": "\n".join(f"{p['name']}={p['example']}" for p in booking)},
         {"id": "check", "kind": "if", "step": "book", "contains": "approved", "else": [],
          "then": [{"id": "team", "kind": "tool", "target": "get_team_absences", "text": ""}]}]
flow_post = lambda name, steps: post("/workflows", urllib.parse.urlencode({
    "name": name, "description": "Leave once a manager approves", "trigger": "chat", "role": "employee", "steps": json.dumps(steps)}))
r = flow_post("smoke-leave", LEAVE)
new = writes()[before:]
trees = [{e["path"]: e.get("content", "") for e in b["tree"]} for u, b in new if u == "trees"]
flow_pr = (r is not None and r.st == 200 and 'id="opened"' in r.body and len(trees) == 1
           and {"tenants/contoso/workflows/smoke-leave.yaml", "platform/agent-runtime/hosted-agents/manifests/workflows/catalog.json"} <= set(trees[0])
           and not any(p.startswith("platform/identity/keycloak/") for p in trees[0])
           and all(x in trees[0].get("tenants/contoso/workflows/smoke-leave.yaml", "")
                   for x in ("approval:\n      role: manager", "then:\n      - id: team"))
           and [b["head"] for u, b in new if u == "pulls"][0].startswith("portal/workflow-smoke-leave-")
           and "as the manager who approved" in [b["body"] for u, b in new if u == "pulls"][0])
s.check("a workflow with an approval and a condition, its tool step filled in only from the parameters the form shows, opens one portal/ PR that says its steps in words, with its file and the runner's files, no Keycloak client (it runs as the approver)",
        flow_pr, f"{r.brief() if r else 'no session'}; files {[sorted(t) for t in trees]}")
before = len(writes())
bad = {"unknown tool": [{"id": "peek", "kind": "tool", "target": "get_salary_moon", "text": ""}],
       "not inside an if": [LEAVE[1] | {"id": "mine", "target": "get_my_absences", "text": ""}, LEAVE[2] | {"step": "mine", "then": [LEAVE[0]]}]}
replies = {why: flow_post("hr-leave-bad", steps) for why, steps in bad.items()}
s.denial("a workflow with an unknown tool, or with an approval inside a branch, is refused with its reason and opens no PR", control=flow_pr,
         blocked=all(r is not None and r.st == 200 and 'id="refused"' in r.body and why in r.body for why, r in replies.items()) and not writes()[before:],
         why=str({why: r.brief() if r else "no session" for why, r in replies.items()}), control_why="building smoke-leave opened no PR")
# The canvas over a workflow on main: change one step's text, then save the same from an outdated copy.
FLOW = "tenants/contoso/workflows/team-absences.yaml"
flow_text = open(os.path.join(os.path.dirname(__file__), "..", "..", "..", FLOW)).read()
r = br.get("user", f"https://{HUB}/workflows/team-absences/edit") if step == "home" else None
opened_flow = re.search(r'name="version" value="(\w+)"', r.body) if r else None
steps = json.loads(html.unescape(re.search(r"data-flow='([^']*)'", r.body)[1])) if opened_flow else []
for st in steps:
    if st["kind"] == "agent":
        st["text"] = "Summarise in one line: {{absences}}"
save = lambda version: post("/workflows/team-absences/edit", urllib.parse.urlencode({"version": version, "max_steps": "4", "steps": json.dumps(steps)}))
before = len(writes())
r = save(opened_flow[1]) if opened_flow else r
new = writes()[before:]
trees = [{e["path"]: e.get("content", "") for e in b["tree"]} for u, b in new if u == "trees"]
edited = trees[0].get(FLOW, "").splitlines() if len(trees) == 1 else []
diff = [(a, b) for a, b in zip(flow_text.splitlines(), edited, strict=False) if a != b]
edit_pr = (r is not None and 'id="opened"' in r.body and len([1 for u, _ in new if u == "pulls"]) == 1 and "tenants/contoso/roles.yaml" not in trees[0]
           and len(edited) == len(flow_text.splitlines()) and [b.strip() for _, b in diff] == ['ask: "Summarise in one line: {{absences}}"'])
s.check("a workflow opened on the canvas and saved with one step changed opens one PR that changes only that line of its file, and no role",
        edit_pr, f"{r.brief() if r else 'no session'}; changed {diff}; files {[sorted(t) for t in trees]}")
before = len(writes())
r = save("0" * 64)
s.denial("saving an outdated copy of a workflow opens no PR", control=edit_pr,
         blocked=r is not None and r.st == 200 and 'id="refused"' in r.body and "changed on main" in r.body and not writes()[before:],
         why=r.brief() if r else "no session", control_why="saving the current copy opened no PR")
before = len(writes())
r = post("/budget", "tokens=123457", origin="https://attacker.example")
s.denial("a form post from another origin, with the owner's session, opens no PR", control=opened,
         blocked=r is not None and r.st == 403 and not writes()[before:], why=r.brief() if r else "no session",
         control_why="the same post from the portal's origin opened no PR")

# The canvas's live check: each step's own error, from the catalog's validation.
steps_json = lambda tool: json.dumps({"trigger": "chat", "steps": [{"id": "mine", "kind": "tool", "target": "get_my_absences", "text": ""},
                                                                   {"id": "more", "kind": "tool", "target": tool, "text": ""}]})
asked = [post("/workflows/check", steps_json(tool)) for tool in ("get_my_absences", "get_salary_moon")]
answers = [json.loads(r.body).get("errors") if r is not None and r.st == 200 else None for r in asked]
live = answers[0] == ["", ""]
s.check("the canvas's check gives a wrong step its own error and valid ones none",
        live and bool(answers[1]) and answers[1][0] == "" and "unknown tool" in answers[1][1], str(answers))

# ---------------------------------------------------------------- no session, no page
ct_ok = ct.start()
tok = ct.token() if ct_ok else ""
r = br.get("anon", "-H", f"Authorization: Bearer {tok}", f"https://{HUB}/")
others = [br.get("anon", "-H", f"Authorization: Bearer {tok}", f"https://{HUB}{p}") for p in ("/workflows/runs", "/workflows/new")]
s.denial("a realm-contoso user's token gets lab-admin's login, never a page (not the workflow runs or builder either)", control=step == "home" and bool(tok),
         blocked=all(x.st == 302 and x.loc.startswith(LOGIN) and x.query.get("client_id") == "hub-portal" for x in (r, *others)),
         why="; ".join(x.brief() for x in (r, *others)),
         control_why="the lab-admin login or Marta's token failed")
r = br.get("anon", "-H", f"Authorization: Bearer {tok}", "-H", f"Origin: https://{HUB}", "--data", steps_json("get_my_absences"), f"https://{HUB}/workflows/check")
s.denial("a realm-contoso user's token can't use the canvas's check", control=live and bool(tok),
         blocked=r.st in (302, 401, 403) and "errors" not in r.body, why=r.brief(), control_why="the owner's session got no answer from it")
# With a session, the user is the session's: a client's own X-Forwarded-Email is replaced.
r = br.get("user", "-H", "X-Forwarded-Email: someone-else@contoso.example", f"https://{HUB}/") if step == "home" else None
s.check("a forged X-Forwarded-Email doesn't change who the portal shows as signed in",
        r is not None and r.st == 200 and f"<b>{EMAIL}</b>" in r.body and "someone-else" not in r.body,
        r.brief() if r else "no session")

# ---------------------------------------------------------------- read-only, edge-only
rc_get, _ = s.k("--as", SA, "-n", "agents", "get", "agent", "smoke-hub-agent", "-o", "name")
rc_del, out = s.k("--as", SA, "-n", "agents", "delete", "agent", "smoke-hub-agent", "--dry-run=server")
s.denial("the portal's ServiceAccount can read Agents but not delete one", control=rc_get == 0,
         blocked=rc_del != 0 and "forbidden" in out.lower(), why=out[-200:])
rc_list, _ = s.k("--as", SA, "-n", "agents", "get", "deployments", "-o", "name")
rc_del, out = s.k("--as", SA, "-n", "agents", "delete", "deployment", "contoso-assistant", "--dry-run=server")
s.denial("the portal's ServiceAccount can list the agents' Deployments but not delete one", control=rc_list == 0,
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
