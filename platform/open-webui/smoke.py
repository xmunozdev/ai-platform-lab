#!/usr/bin/env python3
"""Open WebUI (hosted chat) in agents (ADRs 0018, 0031).

A logged-out browser at code.lab (the public edge) signs in to realm contoso as Marta with her
password only; her Open WebUI token drives the API checks. Proven: Open WebUI's password sign-in,
sign-up and X-Forwarded-Email get no session; a chat tool turn calls lab-gateway's /mcp as Marta and gets only her rows; a
search question is answered from web_search on /mcp, traced as Marta; a model that never stops calling tools is cut off after 16 rounds; with her contoso session ended
no /mcp request leaves Open WebUI; chats reach the gateway's aliases on listener web with the
catalog's prompt, traced as Marta; risky features and built-in web search are off; chat history
survives a pod replacement; one daily token budget per user spans OpenCode's listener and the
web chat, and role platform-admin has none and is Open WebUI's admin; listener web takes only
Open WebUI's tokens, and Open WebUI can't reach the keyed listener chat; Open WebUI reaches only what it needs and no internet."""
import datetime, os, re, sys, time, uuid
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import CODE, Browser, Contoso, Smoke, jload, wait_until

A, P = "agents", "platform"
OW = "http://open-webui:8080"
GWURL = f"http://lab-gateway.{P}.svc.cluster.local:8082/v1"
MARTA = "marta@contoso.example"
s = Smoke("platform/open-webui")

br = Browser(s, "smoke-ow-node")
chat = s.probe(A, "smoke-chat", {"lab.ai/chat-client": "true"}, image=s.CURL)
none = s.probe(A, "smoke-none", {"role": "other"})
target = s.probe(A, "smoke-target", {"smoke-role": "egress-target"}, cmd=("httpd", "-f", "-p", "443", "-h", "/tmp"),
                 pod_security={"sysctls": [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]})
ctl = s.probe(A, "smoke-egress-ctl", {"smoke-role": "egress-control"})
inet = s.probe(s.NODE_NS, "smoke-ow-inet")  # no NetworkPolicy there: the internet control
# May send to listener web (e2e policy) and carries Open WebUI's gateway label, but has no
# open-webui token.
web = s.probe(A, "smoke-web", {"smoke-role": "egress-control", "lab.ai/gateway-web-client": "true"}, image=s.CURL)
s.ready(chat, none, target, ctl, web, inet)
ct = Contoso(s, "ow")
ct_ok = ct.start()  # mints Marta's valid contoso token for another client (lab-cli)
br.start()


def api(method, path, token="", body=None, email="", timeout=90):
    """(status, parsed body or raw text) of an Open WebUI API call from the chat client."""
    args = ["-X", method]
    args += ["-H", f"Authorization: Bearer {token}"] if token else []
    args += ["-H", "content-type: application/json", "-d", body] if body else []
    args += ["-H", f"X-Forwarded-Email: {email}"] if email else []
    code, text = s.curl(chat, OW + path, *args, timeout=timeout)
    return code, jload(text, text)


def kca(*args):
    """kcadm on realm contoso as the bootstrap admin, inside the Keycloak pod."""
    script = ('kc=/opt/keycloak/bin/kcadm.sh cfg=/tmp/kcadm-smoke-ow.config; trap \'rm -f "$cfg"\' EXIT; '
              'KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" $kc config credentials --config "$cfg" '
              '--server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" >/dev/null 2>&1; '
              '$kc "$@" --config "$cfg" -r contoso')
    return s.k("-n", "identity", "exec", "deploy/keycloak", "-c", "keycloak", "--", "bash", "-c", script, "kca", *args)[1]


def ow_pod_ip():
    return s.out("-n", A, "get", "pods", "-l", "app=open-webui", "-o", "jsonpath={.items[0].status.podIP}")


def gateway_spans(since, search=100):
    """Attributes of lab-gateway's spans since `since` from Open WebUI's pod (Jaeger v3 API, OTLP JSON)."""
    iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = jload(s.raw("/api/v1/namespaces/observability/services/http:jaeger:16686/proxy/api/v3/traces"
                    f"?query.service_name=lab-gateway&query.start_time_min={iso(since - 60)}"
                    f"&query.start_time_max={iso(time.time() + 60)}&query.search_depth={search}"), {}) or {}
    ip, out = ow_pod_ip(), []
    for r in (d.get("result") or {}).get("resourceSpans", []):
        for ss in r.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                a = {x["key"]: list(x["value"].values())[0] for x in sp.get("attributes", [])}
                if a.get("client.address") == ip and int(sp["startTimeUnixNano"]) >= int(since) * 10**9:
                    out.append(a)
    return out


mcp_calls = lambda since: [a for a in gateway_spans(since) if a.get("mcp.method.name") == "tools/call"]

# ---------------------------------------------------------------- sign-in as Marta
# The SSO-idle case (30 min) can't be waited for: client open-webui's lifespan drops to 5 min for
# this run (restored on exit), so every use is a refresh, as after idling.
ow_cid = kca("get", "clients", "-q", "clientId=open-webui", "--fields", "id", "--format", "csv", "--noquotes").splitlines()[-1:]
marta_id = kca("get", "users", "-q", "username=marta", "-q", "exact=true", "--fields", "id", "--format", "csv",
               "--noquotes").splitlines()[-1:]
ow_cid, marta_id = (ow_cid or [""])[0], (marta_id or [""])[0]
lifespan = lambda v: kca("update", "clients/" + ow_cid, "-s", f'attributes."access.token.lifespan"={v}')
if ow_cid:
    lifespan(300)
    s.on_exit(lambda: lifespan(600))
token, step = "", "code.lab"
br.new_jar("ow")
home = br.get("ow", f"https://{CODE}/")
r = br.follow("ow", br.get("ow", f"https://{CODE}/oauth/oidc/login"))
f = r.form("password")
s.check("a logged-out browser at code.lab gets Open WebUI, whose sign-in is realm contoso's login page",
        home.st == 200 and "<title>Open WebUI" in home.body and bool(f) and "/realms/contoso/" in f["action"],
        f"home {home.brief()} / sign-in {r.brief()}")
if f and "/realms/contoso/" in f["action"]:
    step = "contoso password"
    r = br.follow("ow", br.submit("ow", "password", r, username="marta",
                                  password=s.secret("identity", "keycloak-contoso-users", "marta")))
if step == "contoso password" and r.st == 302 and r.loc.startswith(f"https://{CODE}/oauth/oidc/callback?"):
    step, r = "callback", br.get("ow", r.loc)
    token = next((c.split(";")[0].split("=", 1)[1] for c in r.cookies if c.startswith("token=")), "")
code, me = api("GET", "/api/v1/auths/", token) if token else (0, {})
signed_in = s.check("through code.lab, realm contoso as Marta with her password only: Open WebUI user marta, role user",
                    code == 200 and isinstance(me, dict) and (me.get("email"), me.get("role")) == (MARTA, "user"),
                    f"stopped at '{step}': {r.brief()} / me {code}")
chats = []
s.on_exit(lambda: [api("DELETE", f"/api/v1/chats/{c}", token) for c in chats if token])

# The internet's view: no Open WebUI password, sign-up or trusted header gets a session.
br.new_jar("anon")
pub = lambda path, body="", *h: br.get("anon", "-o", "/dev/null", *h, *(["-H", "content-type: application/json", "-d", body]
                                                                         if body else []), f"https://{CODE}{path}").st
creds = '{"email":"%s","password":"%s"}' % (MARTA, s.secret("identity", "keycloak-contoso-users", "marta"))
si, su = pub("/api/v1/auths/signin", creds), pub("/api/v1/auths/signup", creds[:-1] + ',"name":"x"}')
m = pub("/api/models", "", "-H", f"X-Forwarded-Email: {MARTA}")
m2 = api("GET", "/api/models", email=MARTA)[0]  # in-cluster: the header reaches Open WebUI
s.denial("through code.lab, Open WebUI's password sign-in and sign-up are refused and X-Forwarded-Email is no login",
         control=signed_in, blocked=(si, su, m, m2) == (403, 403, 401, 401),
         why=f"sign-in {si}, sign-up {su}, models {m} (edge) / {m2} (in-cluster)")


# ---------------------------------------------------------------- chat through lab-gateway
# Before the tool turns: those end Marta's contoso session, and Open WebUI's model calls carry
# her (refreshed) token.
code, d = api("GET", "/api/models", token)
_, cfg = api("GET", "/api/config", token)
ids = " ".join(sorted(x["id"] for x in d.get("data", []))) if isinstance(d, dict) else str(d)[:80]
# contoso-assistant (platform/contoso-assistant) is offered too where it is deployed.
s.check("the chat offers exactly the gateway's aliases coder, fast, judge (default coder)",
        code == 200 and ids.replace(" contoso-assistant", "") == "coder fast judge" and isinstance(cfg, dict) and cfg.get("default_models") == "coder",
        f"{code} '{ids}'")
t0 = time.time()
code, d = api("POST", "/api/chat/completions", token,
              '{"model":"fast","stream":false,"messages":[{"role":"user","content":"Reply with one word: ok"}]}')
reply = " ".join(((d.get("choices") or [{}])[0].get("message", {}).get("content") or "").split())[:80] if isinstance(d, dict) else ""
chatted = s.check("a chat on fast through Open WebUI gets the gateway's answer", code == 200 and reply.startswith("mock groq-"),
                  f"{code} '{reply or str(d)[:120]}'")
s.check("the model got the Contoso assistant prompt as its system message",
        "(system: You are the Contoso Iberia assistant" in str(d), reply)
traced = wait_until(lambda: [a.get("enduser.pseudo.id") for a in gateway_spans(t0, 50)
                               if a.get("agw.ai.original_model") == "fast"], 45, step=3) or []
s.check("lab-gateway's model span of the chat (alias fast, from Open WebUI) carries Marta's sub",
        chatted and marta_id and marta_id in traced, f"subs {traced}")


def turn(title, message="What are my absences?"):
    """A chat tool turn as the signed-in user through the edge: tool server lab-mcp, model coder
    (the e2e Gemini mock calls the tool named in the message). Returns (saved chat text, done)."""
    auth = ["-H", "content-type: application/json", "-H", f"Authorization: Bearer {token}"]
    r = br.get("ow", *auth, "-d", '{"chat":{"title":"%s","messages":[]}}' % title, f"https://{CODE}/api/v1/chats/new")
    cid = (r.json() or {}).get("id", "") if isinstance(r.json(), dict) else ""
    if not re.fullmatch(r"[0-9a-f-]{36}", cid):
        return "no chat: " + r.brief(), False
    chats.append(cid)
    mid = str(uuid.uuid4())
    body = ('{"model":"coder","stream":true,"chat_id":"%s","id":"%s","tool_ids":["server:mcp:lab-mcp"],'
            '"params":{"function_calling":"native"},"messages":[{"role":"user","content":"%s"}]}' % (cid, mid, message))
    br.get("ow", "-o", "/dev/null", *auth, "-d", body, f"https://{CODE}/api/chat/completions", timeout=150)
    saved = None
    for _ in range(30):
        saved = br.get("ow", *auth, f"https://{CODE}/api/v1/chats/{cid}")
        msg = (((saved.json() or {}).get("chat") or {}).get("history") or {}).get("messages", {}).get(mid, {}) \
            if isinstance(saved.json(), dict) else {}
        if msg.get("done") is True:
            return saved.body, True
        time.sleep(2)
    return saved.body if saved else "", False


rows = lambda text: " ".join(sorted(set(re.findall(r"ABS-\d+", text)), key=lambda x: int(x[4:]))) or "none"
if not signed_in:
    s.skip("chat tool turns through /mcp as Marta", "control: no signed-in user")
else:
    t0 = time.time()
    text, done = turn("smoke-ow-tool")
    one = s.check("a chat tool turn get_my_absences as Marta returns only her rows", rows(text) == "ABS-1 ABS-2 ABS-3",
                  f"rows '{rows(text)}' {text[-120:]}")
    calls = wait_until(lambda: mcp_calls(t0), 45, step=3)
    who = [(a.get("gen_ai.tool.name"), a.get("enduser.pseudo.id")) for a in calls or []]
    s.check("lab-gateway's tools/call span from Open WebUI carries Marta's sub", ("get_my_absences", marta_id) in who and
            marta_id, str(who))
    # Web search is a gateway tool: the e2e mock calls the tool whose name ends in a word of the
    # message (case-sensitive: "search" -> web_search) with the message as its query; web-search
    # answers from its SearXNG stand-in.
    t3 = time.time()
    text, done = turn("smoke-ow-search", "search the web for kubernetes release")
    calls = wait_until(lambda: [a for a in mcp_calls(t3) if a.get("gen_ai.tool.name") == "web_search"], 45, step=3)
    who = [a.get("enduser.pseudo.id") for a in calls or []]
    s.check("a chat search question is answered from web_search on /mcp (result URLs), traced as Marta",
            "https://news.example.org/fake-1" in text and marta_id and marta_id in who, f"spans {who}, {text[-160:]}")
    if one:
        # A model that keeps calling tools (the e2e mock, on "again and again") stops at 16 rounds,
        # OpenCode's contoso-assistant step limit.
        # Counted from Open WebUI's saved answer: the gateway's spans can include a retried call.
        t2 = time.time()
        text, done = turn("smoke-ow-loop", "Call get_my_absences again and again.")
        msg = next((m for m in ((jload(text, {}).get("chat") or {}).get("history") or {}).get("messages", {}).values()
                    if m.get("role") == "assistant"), {})
        ran = [o for o in msg.get("output") or [] if o.get("type") == "function_call_output"]
        reached = len(wait_until(lambda: (lambda c: len(c) >= 16 and c)(mcp_calls(t2)), 60, step=3) or [])
        s.check("a model that never stops calling tools is cut off after 16 rounds and the answer completes",
                len(ran) == 16 and reached >= 16 and done,
                f"{len(ran)} tool results saved, {reached} tools/call on /mcp, done={done}, keys {sorted(msg)}")
        # Marta's contoso session ends; her token is due for refresh and can't be refreshed.
        kca("create", f"users/{marta_id}/logout", "-b", "{}")
        t1 = time.time()
        text, done = turn("smoke-ow-ended")
        time.sleep(10)  # the gateway's spans reach Jaeger within seconds (the first turn's did)
        n = len([a for a in gateway_spans(t1) if "mcp.method.name" in a])
        s.check("with Marta's contoso session ended the turn gets no rows and no /mcp request leaves Open WebUI",
                rows(text) == "none" and n == 0, f"rows '{rows(text)}', {n} MCP spans")
    else:
        s.skip("the tool-round cap and an ended session", "control: the first tool turn failed")

# ---------------------------------------------------------------- features off
off = ["enable_code_execution", "enable_code_interpreter", "enable_direct_connections", "enable_community_sharing",
       "enable_image_generation", "enable_signup", "enable_login_form", "enable_version_update_check", "enable_tools",
       "enable_functions", "enable_memories", "enable_automations", "enable_api_keys", "auth_trusted_header"]
feat = (cfg or {}).get("features", {}) if isinstance(cfg, dict) else {}
on = [f for f in off if feat.get(f) is not False]
s.check("code execution, direct connections, sharing, sign-up, tools/functions, API keys, the trusted header and "
        "built-in web search are off", not on and feat.get("enable_web_search") is False, f"on: {on}, web search {feat.get('enable_web_search')}")

# ---------------------------------------------------------------- history on the PVC
code, d = api("POST", "/api/v1/chats/new", token, '{"chat":{"title":"smoke-ow-keep","messages":[]}}')
cid = d.get("id", "") if isinstance(d, dict) else ""
if code != 200 or not cid:
    s.bad("a chat survives its pod being replaced", f"creating it failed: {code} {str(d)[:120]}")
else:
    chats.append(cid)
    old = s.out("-n", A, "get", "pods", "-l", "app=open-webui", "-o", "jsonpath={.items[0].metadata.name}")
    s.k("-n", A, "delete", "pod", "-l", "app=open-webui", "--wait=true", "--timeout=120s", timeout=150)
    wait_until(lambda: (lambda p: p and p != old)(s.out("-n", A, "get", "pods", "-l", "app=open-webui", "-o",
                                                        "jsonpath={.items[0].metadata.name}")), 120)
    s.k("-n", A, "wait", "pod", "-l", "app=open-webui", "--for=condition=Ready", "--timeout=300s", timeout=330)
    time.sleep(10)
    code, lst = api("GET", "/api/v1/chats/", token)
    s.check("a chat is still listed after its pod is replaced",
            code == 200 and isinstance(lst, list) and cid in [c.get("id") for c in lst], f"{code} {str(lst)[:120]}")

# ---------------------------------------------------------------- network
def ptcp(app, host, port):
    """True if the app's own pod connects (its image has python3)."""
    return s.k("-n", A, "exec", "deploy/" + app, "--", "python3", "-c",
               "import socket, sys\ns = socket.socket(); s.settimeout(5)\n"
               "try: s.connect((sys.argv[1], int(sys.argv[2]))); print('OPEN')\nexcept Exception: print('CLOSED')",
               host, str(port))[1].endswith("OPEN")


node = s.out("get", "nodes", "-o", "jsonpath={.items[0].status.addresses[?(@.type==\"InternalIP\")].address}")
needs = {"lab-gateway:8082 (web)": ptcp("open-webui", f"lab-gateway.{P}.svc", 8082),
         "lab-gateway:80 (/mcp)": ptcp("open-webui", f"lab-gateway.{P}.svc", 80),
         "keycloak:8080": ptcp("open-webui", "keycloak.identity.svc", 8080)}
s.check("Open WebUI reaches what it needs: lab-gateway (web, /mcp), Keycloak", all(needs.values()), str(needs))
idsvc = [(f"{x['metadata']['name']}.identity.svc", x["spec"]["ports"][0]["port"])
         for x in s.get("-n", "identity", "services").get("items", []) if x["metadata"]["name"] not in ("keycloak", "keycloak-nodeport")]
others = [(node, 6443), (node, 10250), ("kubernetes.default.svc", 443), ("otel-collector.observability.svc", 4317),
          (f"lab-gateway.{P}.svc", 8080), *idsvc]
reached = [f"{h}:{p}" for h, p in others if ptcp("open-webui", h, p)]
s.denial("Open WebUI reaches nothing else (the node, the API server, the collector, lab-gateway's keyed listener chat, "
         "identity's other Services)", control=needs["lab-gateway:8082 (web)"], blocked=not reached, why=" ".join(reached))
if s.internet("a control pod in lab-smoke reaches public 1.1.1.1:443", s.tcp(inet, "1.1.1.1", 443)):
    s.check("Open WebUI can't reach the internet", not ptcp("open-webui", "1.1.1.1", 443), "reached 1.1.1.1:443")
tip = s.out("-n", A, "get", "pod", "smoke-target", "-o", "jsonpath={.status.podIP}")
tgt = bool(tip) and s.tcp(ctl, tip, 443)
cc = s.tcp(chat, "open-webui", 8080)
s.denial("an unlabelled pod has no path to Open WebUI", control=cc, blocked=not s.tcp(none, "open-webui", 8080),
         control_why="the chat client can't reach Open WebUI")
# smoke-egress-ctl may send to Open WebUI: CLOSED is its ingress rule (no header spoofing).
s.denial("Open WebUI's ingress rejects an unlabelled pod whose egress allows it", control=cc and tgt,
         blocked=not s.tcp(ctl, "open-webui", 8080))
# Listener web: smoke-egress-ctl may send to the proxy but lacks the label; smoke-web has the label
# but no open-webui token.
s.denial("an unlabelled pod can't connect to lab-gateway's listener web", control=s.tcp(web, f"lab-gateway.{P}.svc", 8082),
         blocked=not s.tcp(ctl, f"lab-gateway.{P}.svc", 8082), control_why="the labelled probe can't connect")
ask = lambda tok: s.curl(web, GWURL + "/chat/completions", "-o", "/dev/null", *(["-H", f"Authorization: Bearer {tok}"] if tok else []),
                         "-H", "content-type: application/json", "-d", '{"model":"fast","messages":[{"role":"user","content":"ok"}]}')[0]
other_app = ct_ok and ct.token()  # Marta's valid contoso token, issued to another client
codes = (ask(""), ask(other_app) if other_app else 0)
s.denial("listener web: no token -> 401, Marta's valid token from another client -> 403", control=chatted and bool(other_app),
         blocked=codes == (401, 403), why=str(codes), control_why="Open WebUI's chat or the other client's token failed")

# ---------------------------------------------------------------- one daily token budget per user
def signin(user):
    """Open WebUI token of a contoso user signed in through code.lab ("" on failure)."""
    br.new_jar(user)
    r = br.follow(user, br.get(user, f"https://{CODE}/oauth/oidc/login"))
    if not r.form("password"):
        return ""
    r = br.follow(user, br.submit(user, "password", r, username=user,
                                  password=s.secret("identity", "keycloak-contoso-users", user)))
    if r.st != 302 or not r.loc.startswith(f"https://{CODE}/oauth/oidc/callback?"):
        return ""
    return next((c.split(";")[0].split("=", 1)[1] for c in br.get(user, r.loc).cookies if c.startswith("token=")), "")


def gw_http(tok, message):
    """Status of a model call on lab-gateway's listener http (OpenCode's path), from Open WebUI's pod."""
    script = ("import json, sys, urllib.request, urllib.error\n"
              "req = urllib.request.Request('http://lab-gateway.platform.svc.cluster.local/v1/chat/completions',"
              " json.dumps({'model': 'fast', 'messages': [{'role': 'user', 'content': sys.argv[2]}]}).encode(),"
              " {'Authorization': 'Bearer ' + sys.argv[1], 'content-type': 'application/json'})\n"
              "try: print(urllib.request.urlopen(req, timeout=60).status)\n"
              "except urllib.error.HTTPError as e: print(e.code)")
    out = s.k("-n", A, "exec", "deploy/open-webui", "--", "python3", "-c", script, tok, message)[1].splitlines()
    return int(out[-1]) if out and out[-1].isdigit() else 0


def web_chat(tok):
    """(served, refused by the gateway's rate limit) for a web chat call."""
    code, d = api("POST", "/api/chat/completions", tok,
                  '{"model":"fast","stream":false,"messages":[{"role":"user","content":"Reply with one word: ok"}]}')
    return code == 200 and "mock groq-" in str(d), code == 429 or "rate limit" in str(d).lower()


# Ana spends her whole day (the e2e budget is 20000) through OpenCode's listener in one call.
ana, marta, ana_cli = signin("ana"), signin("marta"), ct_ok and ct.mint("ana")
spent = bool(ana_cli) and gw_http(ana_cli, "spend 20000 tokens") == 200
after = gw_http(ana_cli, "ok") if spent else 0
s.check("Ana past her daily token budget on listener http (OpenCode's path): her next model call there gets 429",
        spent and after == 429, f"spent={spent}, then {after}")
s.denial("the web chat refuses Ana's model calls too (one budget per user across OpenCode and the web)",
         control=bool(ana and marta) and web_chat(marta)[0], blocked=after == 429 and web_chat(ana) == (False, True),
         control_why="Marta's web chat failed (or a sign-in failed)")

# ---------------------------------------------------------------- platform-admin: admin, no budget
pa = signin("platform-admin")
pa_role = (api("GET", "/api/v1/auths/", pa)[1] or {}).get("role") if pa else None
s.denial("Open WebUI admin is role platform-admin's: platform-admin signed in at code.lab is admin, Marta a user",
         control=pa_role == "admin", blocked=signed_in, control_why=f"platform-admin's role: {pa_role}")
# Past the users' daily budget (20000 in e2e) in one call; Ana, past hers above, is refused.
spend = '{"model":"fast","stream":false,"messages":[{"role":"user","content":"spend 30000 tokens"}]}'
pa_spent = bool(pa) and api("POST", "/api/chat/completions", pa, spend)[0] == 200
pa_after = web_chat(pa) if pa_spent else (False, False)
ana_now = web_chat(ana) if ana else (False, False)
s.check("platform-admin past the users' daily token budget still gets model answers (Ana past hers gets 429)",
        pa_after == (True, False) and ana_now == (False, True), f"spent={pa_spent}, then {pa_after}; Ana {ana_now}")

s.flux_ready()
s.done()
