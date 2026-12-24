#!/usr/bin/env python3
"""public-gateway, the lab's only public entry (ADR 0016): HTTP redirects to HTTPS; every public
name serves the issued certificate; auth exposes the realm logins and the admin console and nothing
else (no traversal, no spoofed forwarded headers), and a master login needs TOTP and locks after
wrong passwords (ADR 0033); the model API is public under auth.lab/eval and api.lab only; only
public-gateway is a LoadBalancer; the proxy reaches only Keycloak, solvers, xDS and the routes'
backends. auth.lab/eval serves CI's eval identities only (ADR 0030); api.lab serves the model API and
/mcp to contoso users' tokens (`lab proxy` from anywhere). "The internet" is a hostNetwork curl pod calling the LoadBalancer IP (the Edge check workflow
repeats it from the real internet)."""
import json, os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import AUTH, CODE, HUB, Browser, Contoso, Smoke, jload, secret_env, totp, wait_until

P = "platform"
ISSUER = f"https://{AUTH}/realms/lab-admin"
EVAL = f"https://{AUTH}/eval"
API = "api.lab.xmunoz.dev"
BUDGET_USER = "smoke-budget-eval"
s = Smoke("platform/edge/public-gateway")

br = Browser(s, "smoke-pgw-node")
# The proxy's labels, without app.kubernetes.io/name, so Service public-gateway doesn't select it.
pgw = s.probe(P, "smoke-pgw", {"gateway.networking.k8s.io/gateway-name": "public-gateway",
                               "gateway.networking.k8s.io/gateway-class-name": "agentgateway",
                               "lab.ai/keycloak-client": "true"})
solver = s.probe(P, "smoke-solver", {"acme.cert-manager.io/http01-solver": "true"},
                 cmd=("httpd", "-f", "-p", "8089", "-h", "/tmp"))
none = s.probe(P, "smoke-none", {"role": "other"})
# The proxy's egress policy applies, but without lab.ai/keycloak-client: Keycloak must refuse it.
nolabel = s.probe(P, "smoke-pgw-nolabel", {"gateway.networking.k8s.io/gateway-name": "public-gateway"})
s.ready(pgw, solver, none, nolabel)
if not br.start():
    s.bad("the public entry has a LoadBalancer IP and a certificate chain", f"LB '{br.lb}'")
api_res = ["--resolve", f"{API}:443:{br.lb}", "--resolve", f"{API}:80:{br.lb}"]  # br.res has the other names
get = lambda url, *a: br.get("pg", *a, *api_res, url)

# ---------------------------------------------------------------- HTTP and the certificate
for path in (f"{AUTH}/x?y=1", f"{AUTH}/realms/lab-admin/.well-known/openid-configuration", f"{CODE}/"):
    r = get("http://" + path)
    s.check(f"http://{path} -> 301 https://{path}", (r.st, r.loc) == (301, "https://" + path), f"{r.st} {r.loc}")
leaf = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", s.secret(P, "public-gateway-tls", "tls.crt"), re.S)
for host in (AUTH, CODE, HUB, API):
    rc, out = s.sh(br.pod, 'h="$1"; shift; curl -sS -m 20 --cacert /tmp/ca.pem "$@" -o /dev/null -w "%{certs}" "https://$h/"',
                   host, *br.res, *api_res)
    served = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", out, re.S)
    san = (re.findall(r"X509v3 Subject Alternative Name:\s*(.*)", out) or [""])[0]
    s.check(f"https://{host} serves the issued certificate for every public name (verified against Pebble's chain)",
            rc == 0 and leaf and served and served.group(0).split() == leaf.group(0).split()
            and all(f"DNS:{h}" in san for h in (AUTH, CODE, HUB, API)), out[-200:] if rc else san)

# ---------------------------------------------------------------- auth: realm logins only
r = get(f"https://{AUTH}/realms/lab-admin/.well-known/openid-configuration")
d = jload(r.body, {}) or {}
# token_endpoint follows the request (backchannel-dynamic): https proves the forwarded headers.
disc = s.check("discovery through public-gateway: issuer and token endpoint on https://auth",
               (d.get("issuer"), d.get("token_endpoint")) == (ISSUER, ISSUER + "/protocol/openid-connect/token"), r.brief())
r = get(f"https://{AUTH}/realms/lab-admin/.well-known/openid-configuration", "-H", "X-Forwarded-Proto: http",
        "-H", "X-Forwarded-Host: evil.example", "-H", "X-Forwarded-Port: 8443")
s.check("a client's own X-Forwarded-Proto/Host/Port don't reach Keycloak",
        (jload(r.body, {}) or {}).get("token_endpoint") == ISSUER + "/protocol/openid-connect/token", r.brief())
login = get(f"https://{AUTH}/realms/lab-admin/protocol/openid-connect/auth?client_id=hub-portal&response_type=code"
            f"&scope=openid&redirect_uri=https%3A%2F%2F{HUB}%2Foauth2%2Fcallback"
            "&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM&code_challenge_method=S256")  # PKCE required
assets = sorted(set(re.findall(r'"(/resources/[^"]*)"', login.body)))
broken = [a for a in assets if get(f"https://{AUTH}{a}", "-o", "/dev/null").st != 200]
page = s.check("the lab-admin login page and every /resources asset it loads answer 200",
               login.st == 200 and assets and not broken, f"page {login.st}, {len(assets)} assets, failing {broken}")
r = get(f"https://{AUTH}/realms/contoso/protocol/openid-connect/auth?client_id=lab-cli&response_type=code&scope=openid"
        "&redirect_uri=http%3A%2F%2F127.0.0.1%3A8765%2Fcb&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        "&code_challenge_method=S256")  # the RFC 7636 example challenge; nothing is redeemed
s.check("realm contoso's login page for lab-cli (PKCE, loopback redirect) answers through public-gateway",
        r.st == 200 and 'id="kc-form-login"' in r.body, r.brief())
paths = ["/", "/realms/lab-adminX/", "/realms/masterX/", "/adminX/", "/realms/", "/metrics", "/health", "/js/keycloak.js"]
open_ = {p: c for p in paths if (c := get(f"https://{AUTH}{p}", "-o", "/dev/null").st) != 404}
s.denial("/, /metrics, /health and other unrouted paths on auth return 404", control=disc and page, blocked=not open_,
         why=str(open_))
# agentgateway rejects a non-normalized path (400) before routing, or the normalized one has no route.
tricks = ["/realms/lab-admin/../../metrics", "/realms/lab-admin/%2e%2e/%2e%2e/health", "/resources/..%2f..%2fhealth",
          "/resources/..;/js/keycloak.js"]
leaks = {}
for p in tricks:
    r = get(f"https://{AUTH}{p}", "--path-as-is")
    if r.st not in (400, 404):
        leaks[p] = r.st
s.denial("path traversal out of the routed prefixes is refused", control=disc and page, blocked=not leaks, why=str(leaks))
routed = s.k("-n", P, "get", "httproute", "public-gateway-open-webui")[0] == 0  # added by platform/experience/open-webui
r = get(f"https://{CODE}/realms/lab-admin/.well-known/openid-configuration")
# Routed: Open WebUI answers unknown paths with its own page.
s.check("code.lab doesn't serve Keycloak", r.st == (200 if routed else 404) and '"issuer"' not in r.body, r.brief())

# ---------------------------------------------------------------- the model API is public under auth.lab/eval and api.lab only
ctl = s.curl(br.pod, "http://127.0.0.1:30080/v1/models", "-o", "/dev/null")[0]  # 401: no token on lab-gateway
body = '{"model":"fast","messages":[{"role":"user","content":"hi"}],"max_tokens":1}'
wrong = {}
for base in (f"https://{AUTH}", f"https://{CODE}", f"https://{br.lb}", f"http://{br.lb}"):
    k = ["-k"] if base == f"https://{br.lb}" else []  # by IP: the certificate is for the names
    codes = (get(base + "/v1/models", "-o", "/dev/null", *k).st,
             get(base + "/v1/chat/completions", "-o", "/dev/null", *k, "-H", "content-type: application/json", "-d", body).st)
    # code.lab: Open WebUI's page for the GET, 405 for the POST (it has no /v1 API).
    want = ((301,), (301,)) if base.startswith("http:") else ((200,), (405,)) if base == f"https://{CODE}" and routed \
        else ((404,), (404,))
    if any(c not in w for c, w in zip(codes, want, strict=True)):
        wrong[base] = codes
s.denial("/v1/models and /v1/chat/completions aren't served on auth.lab, code.lab or the bare IP", control=ctl == 401,
         blocked=not wrong, why=str(wrong), control_why=f"lab-gateway's loopback NodePort answered {ctl}, not 401")
exposed = sorted(f"{x['metadata']['namespace']}/{x['metadata']['name']}:{x['spec']['type']}"
                 for x in s.get("svc", "-A").get("items", []) if x["spec"]["type"] != "ClusterIP")
s.check("nothing else is exposed: public-gateway is the only LoadBalancer, the NodePorts are the loopback ones",
        exposed == ["identity/keycloak-nodeport:NodePort", "platform/lab-gateway-nodeport:NodePort",
                    "platform/public-gateway:LoadBalancer"], str(exposed))

# ---------------------------------------------------------------- auth.lab/eval: CI's eval identities only
ct = Contoso(s, "pgw")
if not ct.start([secret_env("JD", "jira-digest-agent-client", "client-secret")]):
    s.bad("smoke clients for Marta's tokens in realm contoso", "couldn't create them")


def client_token(client):
    """A client-credentials access token; an eval client's secret is the one Keycloak generated."""
    cid = "" if client == "jira-digest-agent" else ct._client_id(client)
    out = ct._sh('if [ -z "$2" ]; then cs="$JD"; else cs="$(curl -sS -m 30 -H "Authorization: Bearer $AT" '
                 '"$KC/admin/realms/contoso/clients/$2/client-secret" | sed -n "s/.*\\"value\\":\\"\\([^\\"]*\\)\\".*/\\1/p")"; fi; '
                 'curl -sS -m 30 -u "$1:$cs" -d grant_type=client_credentials "$KC/realms/contoso/protocol/openid-connect/token"',
                 client, cid)
    return (jload(out, {}) or {}).get("access_token", "")


def ask(token, base=EVAL):
    """(status, answer) of a chat completion at base (auth.lab/eval or api.lab), the internet's path."""
    auth = ["-H", f"authorization: Bearer {token}"] if token else []
    r = get(f"{base}/v1/chat/completions", "-H", "content-type: application/json",
            *auth, "-d", '{"model":"fast","messages":[{"role":"user","content":"Reply with one word: ok"}],"max_tokens":16}')
    try:
        return r.st, (jload(r.body, {}) or {})["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return r.st, ""


ci = {c: client_token(c) for c in ("eval-ci-employee", "eval-ci-hr")}
answers = {c: wait_until(lambda t=t: (a := ask(t))[0] == 200 and a[1] and a, 60, step=5) if t else None for c, t in ci.items()}
evals = s.check("each CI eval identity's client-credentials token gets a model answer at auth.lab/eval",
                all(answers.values()), str({c: ask(t)[0] if t else "no token" for c, t in ci.items() if not answers[c]}))
s.denial("no token at auth.lab/eval → 401", control=evals, blocked=ask("")[0] == 401)
others = {"marta": ct.token(), "jira-digest-agent": client_token("jira-digest-agent")}
got = {who: ask(t)[0] if t else "no token" for who, t in others.items()}
s.denial("Marta's and the jira-digest agent's valid tokens get 403 at auth.lab/eval", control=evals,
         blocked=got == {"marta": 403, "jira-digest-agent": 403}, why=str(got))

# Role tools over /mcp (needs platform/ai-gateway/mcp-gateway): eval-ci-hr lists and calls get_salary_bands
# (contoso-hr through the OBO exchange); eval-ci-employee doesn't list it.
def mcp(token, *msgs, base=EVAL):
    """The JSON-RPC answer to the last of msgs, after initialize, in one MCP session at base."""
    hs = ["-H", "content-type: application/json",
          "-H", "accept: application/json, text/event-stream", "-H", f"authorization: Bearer {token}"]
    init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},' \
           '"clientInfo":{"name":"lab-smoke","version":"0"}}}'
    sid = get(f"{base}/mcp", *hs, "-d", init).headers.get("mcp-session-id", "")
    hs += ["-H", f"mcp-session-id: {sid}"]
    get(f"{base}/mcp", *hs, "-d", '{"jsonrpc":"2.0","method":"notifications/initialized"}')
    body = ""
    for m in msgs:
        body = get(f"{base}/mcp", *hs, "-d", m).body
    data = [l[5:].strip() for l in body.split("\n") if l.startswith("data:")]
    return jload(data[-1] if data else body.strip(), {}) or {}


LIST = '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
names = lambda m: {t.get("name") for t in ((m.get("result") or {}).get("tools") or [])}
rovo = s.k("-n", P, "get", "httproute", "mcp-gateway")[0] == 0  # /mcp's targets ship with platform/ai-gateway/mcp-gateway

# ---------------------------------------------------------------- api.lab: contoso users' tokens, from anywhere
APIURL = f"https://{API}"
marta = wait_until(lambda: (a := ask(ct.token(), APIURL))[0] == 200 and a[1] and a, 60, step=5) if ct.token() else None
tools = names(mcp(ct.token(), LIST, base=APIURL)) if marta and rovo else set()
# Without platform/ai-gateway/mcp-gateway, /mcp has no targets: the model answer alone.
api = s.check("Marta's token at api.lab gets a model answer and /mcp lists her tools",
              bool(marta) and (not rovo or "get_my_absences" in tools),
              f"chat {ask(ct.token(), APIURL)[0] if ct.token() else 'no token'}, tools {sorted(tools)}")
s.denial("no token at api.lab → 401", control=api, blocked=ask("", APIURL)[0] == 401)
got = {c: ask(t, APIURL)[0] if t else "no token" for c, t in ci.items()}
s.denial("CI's eval identities' valid tokens get 403 at api.lab (they have auth.lab/eval)", control=api,
         blocked=set(got.values()) == {403}, why=str(got))

if not rovo:
    s.skip("eval-ci-hr lists and calls get_salary_bands at auth.lab/eval; eval-ci-employee doesn't list it", "platform/ai-gateway/mcp-gateway isn't installed")
else:
    hr_list = names(mcp(ci["eval-ci-hr"], LIST))
    hr_call = (mcp(ci["eval-ci-hr"], '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_salary_bands","arguments":{}}}')
               .get("result") or {"isError": True})
    emp_list = names(mcp(ci["eval-ci-employee"], LIST))
    s.denial("eval-ci-hr lists and calls get_salary_bands at auth.lab/eval; eval-ci-employee doesn't list it",
             control="get_salary_bands" in hr_list and not hr_call.get("isError") and "get_my_absences" in emp_list,
             blocked="get_salary_bands" not in emp_list, why=str(sorted(emp_list)),
             control_why=f"hr lists {sorted(hr_list)}, call error {hr_call.get('isError')}, employee lists {sorted(emp_list)}")

# Budgets (e2e: 300 tokens each, refilled by 150 each minute; the mock reports n tokens for
# "spend n tokens"). The bucket is per `sub`: BUDGET_USER, signed in through client eval-ci-employee
# (its direct grant is on for this check only), spends its own, not the bucket other smokes need;
# eval-ci-hr still gets answers.
cid = ct._client_id("eval-ci-employee")
client = ct.adm("GET", f"/clients/{cid}") or {} if cid else {}
spender = ""
if client.get("id") and ct.add_user(BUDGET_USER, ["employee"]):
    s.on_exit(lambda: ct.adm("PUT", f"/clients/{cid}", client))
    ct.adm("PUT", f"/clients/{cid}", {**client, "directAccessGrantsEnabled": True})
    spender = (jload(ct._sh('curl -sS -m 30 -d grant_type=password -d scope=openid -d client_id=eval-ci-employee --data-urlencode "client_secret=$1" '
                            '--data-urlencode "username=$2" --data-urlencode "password=$3" "$KC/realms/contoso/protocol/openid-connect/token"',
                            client.get("secret", ""), BUDGET_USER, ct.passwords[BUDGET_USER]), {}) or {}).get("access_token", "")
    ct.adm("PUT", f"/clients/{cid}", client)
s.check("setup: the budget caller signs in through client eval-ci-employee", spender,
        f"client read {bool(client.get('id'))}, with its secret {bool(client.get('secret'))}")
rc, out = s.sh(br.pod, 't="$1"; shift; for q in "spend 1000 tokens" "Reply with one word: ok"; do '
               'curl -sS -m 20 -o /dev/null -w "%{http_code} " --cacert /tmp/ca.pem "$@" -H "authorization: Bearer $t" '
               '-d "{\\"model\\":\\"fast\\",\\"max_tokens\\":16,\\"messages\\":[{\\"role\\":\\"user\\",\\"content\\":\\"$q\\"}]}"; done',
               spender or "x", *br.res, "-H", "content-type: application/json",
               f"{EVAL}/v1/chat/completions", timeout=120)
spent = out.split()
s.denial("an eval client's caller past its daily token budget gets 429 at auth.lab/eval; the other identity's budget is its own",
         control=spent[:1] == ["200"] and ask(ci["eval-ci-hr"])[0] == 200, blocked=spent[1:] == ["429"], why=" ".join(spent),
         control_why=f"the caller's calls: {' '.join(spent)}; eval-ci-hr's own call must be 200")

# ---------------------------------------------------------------- the admin console and realm master on auth.lab
con = get(f"https://{AUTH}/admin/master/console/")
urls = dict(re.findall(r'"(authUrl|authServerUrl|serverBaseUrl|adminBaseUrl)": *"([^"]*)"', con.body))
console = s.check("the admin console answers through public-gateway, every URL it hands the browser on https://auth.lab",
                  con.st == 200 and len(urls) == 4 and set(urls.values()) == {f"https://{AUTH}"}, f"{con.st} {urls}")
# A throwaway master user with a known TOTP seed (the owner's admin has TOTP the same way).
seed, pw, who = os.urandom(10).hex(), "Smoke-" + os.urandom(12).hex(), "smoke-master-otp"
cred = {"type": "otp", "userLabel": "smoke", "secretData": json.dumps({"value": seed}),
        "credentialData": json.dumps({"subType": "totp", "digits": 6, "counter": 0, "period": 30, "algorithm": "HmacSHA1"})}


def master_user(create):
    for u in ct.admin("GET", f"/master/users?username={who}&exact=true")[1] or []:
        ct.admin("DELETE", "/master/users/" + u["id"])
    if create:
        ct.admin("POST", "/master/users", {"username": who, "enabled": True, "credentials": [
            {"type": "password", "value": pw, "temporary": False}, cred]})
    u = (ct.admin("GET", f"/master/users?username={who}&exact=true")[1] or [{}])[0]
    if u.get("id"):  # new users get Configure OTP (a default action); this one already has TOTP, like the owner
        ct.admin("PUT", f"/master/users/{u['id']}", {"requiredActions": []})
    return u.get("id", ""), "CONFIGURE_TOTP" in (u.get("requiredActions") or [])


def code_now():
    """A TOTP code in a window not used before (master refuses a reused code)."""
    while time.time() % 30 > 26 or int(time.time() // 30) == code_now.last:
        time.sleep(1)
    code_now.last = int(time.time() // 30)
    return totp(seed)


code_now.last = 0
grant = lambda *a, password=None: get(f"https://{AUTH}/realms/master/protocol/openid-connect/token", "-d",
                                     "grant_type=password", "-d", "client_id=admin-cli", "--data-urlencode",
                                     f"username={who}", "--data-urlencode", f"password={password or pw}", *a).st
s.on_exit(lambda: master_user(False))
uid, enrol = master_user(True)
rest = get(f"https://{AUTH}/admin/realms/master", "-o", "/dev/null").st
s.denial("the admin REST API at auth.lab refuses a call without a token", control=console, blocked=rest == 401, why=str(rest))
# The console's own sign-in (client security-admin-console, PKCE): password, then the TOTP form.
br.new_jar("adm")
cb = f"https://{AUTH}/admin/master/console/"
r = br.get("adm", *api_res, f"https://{AUTH}/realms/master/protocol/openid-connect/auth?client_id=security-admin-console"
           f"&response_type=code&scope=openid&redirect_uri={cb.replace(':', '%3A').replace('/', '%2F')}"
           "&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM&code_challenge_method=S256")
r = br.submit("adm", "password", r, username=who, password=pw)
asked = r.st == 200 and bool(r.form("otp")) and "code=" not in r.loc
r = br.submit("adm", "otp", r, otp=code_now()) if asked else r
signed = s.check("a master user signs in to the admin console at auth.lab with password and TOTP (new users must set TOTP up)",
                 bool(uid) and enrol and console and asked and r.st == 302 and r.loc.startswith(cb) and "code=" in r.loc,
                 f"Configure OTP on create: {enrol}; {r.brief()}")
nototp = grant()
s.denial("a master login with the right password but no TOTP code gets no session", control=signed,
         blocked=asked and nototp in (400, 401), why=f"console asked for TOTP: {asked}; password grant {nototp}")
fails = [grant(password="wrong-" + str(i)) for i in range(6)]
locked = (ct.admin("GET", f"/master/attack-detection/brute-force/users/{uid}")[1] or {}).get("disabled")
late = grant("-d", f"totp={code_now()}")
s.denial("after repeated wrong passwords the master account is locked: the right password and TOTP are refused",
         control=signed, blocked=locked is True and late in (400, 401), why=f"wrong {fails}, locked {locked}, then {late}")
master_user(False)

# ---------------------------------------------------------------- the proxy's network
sip = s.out("-n", P, "get", "pod", "smoke-solver", "-o", "jsonpath={.status.podIP}") or "0.0.0.0"
paths = [("keycloak.identity.svc.cluster.local", 8080), (sip, 8089), ("agentgateway", 9978), ("lab-gateway", 80)]
uses = all(s.tcp(pgw, h, p) for h, p in paths)
s.denial("an unlabelled pod can't use the proxy's egress paths (Keycloak, a solver, xDS, lab-gateway's http)", control=uses,
         blocked=not any(s.tcp(none, h, p) for h, p in paths), control_why="a pod with the proxy's labels can't")
s.denial("Keycloak refuses a pod with the proxy's egress but no lab.ai/keycloak-client label", control=uses,
         blocked=not s.tcp(nolabel, *paths[0]))
others = [("lab-gateway", 8080), ("otel-collector.observability.svc.cluster.local", 4317),
          ("keycloak-postgres.identity.svc.cluster.local", 5432)]
reached = [f"{h}:{p}" for h, p in others if s.tcp(pgw, h, p)]
s.denial("the proxy can't reach lab-gateway's chat listener, the OTel collector or Postgres", control=uses, blocked=not reached,
         why=" ".join(reached))
if s.internet("the node reaches 1.1.1.1:443", s.tcp(br.pod, "1.1.1.1", 443)):
    s.check("the proxy has no internet egress", not s.tcp(pgw, "1.1.1.1", 443), "reached 1.1.1.1:443")
s.flux_ready()
s.done()
