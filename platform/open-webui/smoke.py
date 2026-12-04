#!/usr/bin/env python3
"""Open WebUI (hosted chat) + SearXNG (its web search) in agents (ADRs 0018, 0026).

A user signs in through the edge (oauth2-proxy: a throwaway lab-admin user with TOTP), then to
realm contoso as Marta; her Open WebUI token drives the API checks. Proven: X-Forwarded-Email
alone is no login; a chat tool turn calls lab-gateway's /mcp as Marta and gets only her rows; a
model that never stops calling tools is cut off after 8 rounds; with her contoso session ended
no /mcp request leaves Open WebUI; chats reach the gateway's aliases with the catalog's prompt
and are traced; risky features are off; chat history survives a pod replacement; only Open WebUI
reaches lab-gateway's keyed listener chat; each app reaches only what it needs."""
import datetime, os, re, secrets, sys, time, uuid
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import CODE, Browser, Smoke, jload, wait_until

A, P = "agents", "platform"
OW = "http://open-webui:8080"
GWURL = f"http://lab-gateway.{P}.svc.cluster.local:8080/v1"
MARTA = "marta@contoso.example"
USER = "smoke-ow"
s = Smoke("platform/open-webui")

br = Browser(s, "smoke-ow-node")
chat = s.probe(A, "smoke-chat", {"lab.ai/chat-client": "true"}, image=s.CURL)
none = s.probe(A, "smoke-none", {"role": "other"})
target = s.probe(A, "smoke-target", {"smoke-role": "egress-target"}, cmd=("httpd", "-f", "-p", "443", "-h", "/tmp"),
                 pod_security={"sysctls": [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]})
ctl = s.probe(A, "smoke-egress-ctl", {"smoke-role": "egress-control"})
# May send to listener chat (e2e policy) and carries Open WebUI's gateway label, but not its key.
chat_key = s.probe(A, "smoke-chat-key", {"smoke-role": "egress-control", "lab.ai/gateway-chat-client": "true"}, image=s.CURL)
s.ready(chat, none, target, ctl, chat_key)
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
token, step, r = "", "lab-admin user", None
pw = f"Smoke-{secrets.token_hex(12)}"
br.user("delete", USER)
if br.user("create", USER, f"{USER}@contoso.example", pw):
    s.on_exit(lambda: br.user("delete", USER))
    step, _, _, r = br.login("ow", USER, pw)
    step = "lab-admin login: " + step
    if step.endswith("home"):
        step = "contoso login page"
        r = br.follow("ow", br.get("ow", f"https://{CODE}/oauth/oidc/login"))
        f = r.form("password")
        if f and "/realms/contoso/" in f["action"]:
            step = "contoso password"
            r = br.follow("ow", br.submit("ow", "password", r, username="marta",
                                          password=s.secret("identity", "keycloak-contoso-users", "marta")))
        if step == "contoso password" and r.st == 302 and r.loc.startswith(f"https://{CODE}/oauth/oidc/callback?"):
            step, r = "callback", br.get("ow", r.loc)
            token = next((c.split(";")[0].split("=", 1)[1] for c in r.cookies if c.startswith("token=")), "")
code, me = api("GET", "/api/v1/auths/", token) if token else (0, {})
signed_in = s.check("through oauth2-proxy (lab-admin + TOTP), then realm contoso as Marta: Open WebUI user marta, role user",
                    code == 200 and isinstance(me, dict) and (me.get("email"), me.get("role")) == (MARTA, "user"),
                    f"stopped at '{step}': {r.brief() if r else '-'} / me {code}")
chats = []
s.on_exit(lambda: [api("DELETE", f"/api/v1/chats/{c}", token) for c in chats if token])

m, me2, si = (api("GET", "/api/models", email=MARTA)[0], api("GET", "/api/v1/auths/", email=MARTA)[0],
              api("POST", "/api/v1/auths/signin", body='{"email":"","password":""}', email=MARTA)[0])
s.denial("X-Forwarded-Email alone is no login (models 401, auths 401, no sign-in)", control=signed_in,
         blocked=(m, me2) == (401, 401) and si != 200, why=f"models {m}, auths {me2}, sign-in {si}")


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
    if one:
        # A model that keeps calling tools (the e2e mock, on "again and again") stops at 8 rounds,
        # OpenCode's contoso-assistant step limit.
        t2 = time.time()
        text, done = turn("smoke-ow-loop", "Call get_my_absences again and again.")
        wait_until(lambda: len(mcp_calls(t2)) >= 8, 30, step=3)
        time.sleep(5)
        n = len(mcp_calls(t2))
        s.check("a model that never stops calling tools is cut off after 8 rounds and the answer completes",
                n == 8 and done, f"{n} tools/call, done={done}")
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

# ---------------------------------------------------------------- chat through lab-gateway
code, d = api("GET", "/api/models", token)
_, cfg = api("GET", "/api/config", token)
ids = " ".join(sorted(x["id"] for x in d.get("data", []))) if isinstance(d, dict) else str(d)[:80]
s.check("the chat offers exactly the gateway's aliases coder, fast, judge (default coder)",
        code == 200 and ids == "coder fast judge" and isinstance(cfg, dict) and cfg.get("default_models") == "coder",
        f"{code} '{ids}'")
t0 = time.time()
code, d = api("POST", "/api/chat/completions", token,
              '{"model":"fast","stream":false,"messages":[{"role":"user","content":"Reply with one word: ok"}]}')
reply = " ".join(((d.get("choices") or [{}])[0].get("message", {}).get("content") or "").split())[:80] if isinstance(d, dict) else ""
chatted = s.check("a chat on fast through Open WebUI gets the gateway's answer", code == 200 and reply.startswith("mock groq-"),
                  f"{code} '{reply or str(d)[:120]}'")
s.check("the model got the Contoso assistant prompt as its system message",
        "(system: You are the Contoso Iberia assistant" in str(d), reply)
traced = wait_until(lambda: [a for a in gateway_spans(t0, 50) if a.get("agw.ai.original_model") == "fast"], 45, step=3)
s.denial("lab-gateway traced the chat (alias fast, from Open WebUI)", control=chatted, blocked=bool(traced),
         why="no trace found")

# ---------------------------------------------------------------- features off, search on
off = ["enable_code_execution", "enable_code_interpreter", "enable_direct_connections", "enable_community_sharing",
       "enable_image_generation", "enable_signup", "enable_login_form", "enable_version_update_check", "enable_tools",
       "enable_functions", "enable_memories", "enable_automations", "enable_api_keys", "auth_trusted_header"]
feat = (cfg or {}).get("features", {}) if isinstance(cfg, dict) else {}
on = [f for f in off if feat.get(f) is not False]
s.check("code execution, direct connections, sharing, sign-up, tools/functions, API keys and the trusted header are off; "
        "web search is on", not on and feat.get("enable_web_search") is True, f"on: {on}, web search {feat.get('enable_web_search')}")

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
    """True if the app's own pod connects (both images have python3)."""
    return s.k("-n", A, "exec", "deploy/" + app, "--", "python3", "-c",
               "import socket, sys\ns = socket.socket(); s.settimeout(5)\n"
               "try: s.connect((sys.argv[1], int(sys.argv[2]))); print('OPEN')\nexcept Exception: print('CLOSED')",
               host, str(port))[1].endswith("OPEN")


sx_json = s.k("-n", A, "exec", "deploy/open-webui", "--", "python3", "-c",
              "import json, urllib.request\nr = urllib.request.urlopen('http://searxng:8080/search?q=kubernetes&format=json', timeout=30)\n"
              "print('json', type(json.load(r).get('results')).__name__)")[1]
s.check("SearXNG answers JSON to Open WebUI's pod", sx_json.endswith("json list"), sx_json[-160:])
node = s.out("get", "nodes", "-o", "jsonpath={.items[0].status.addresses[?(@.type==\"InternalIP\")].address}")
needs = {"lab-gateway:8080 (chat)": ptcp("open-webui", f"lab-gateway.{P}.svc", 8080),
         "lab-gateway:80 (/mcp)": ptcp("open-webui", f"lab-gateway.{P}.svc", 80),
         "keycloak:8080": ptcp("open-webui", "keycloak.identity.svc", 8080), "searxng:8080": ptcp("open-webui", "searxng", 8080)}
s.check("Open WebUI reaches what it needs: lab-gateway (chat, /mcp), Keycloak, SearXNG", all(needs.values()), str(needs))
idsvc = [(f"{x['metadata']['name']}.identity.svc", x["spec"]["ports"][0]["port"])
         for x in s.get("-n", "identity", "services").get("items", []) if x["metadata"]["name"] not in ("keycloak", "keycloak-nodeport")]
others = [(node, 6443), (node, 10250), ("kubernetes.default.svc", 443), ("otel-collector.observability.svc", 4317), *idsvc]
reached = [f"{h}:{p}" for h, p in others if ptcp("open-webui", h, p)]
s.denial("Open WebUI reaches nothing else (the node, the API server, the collector, identity's other Services)",
         control=needs["lab-gateway:8080 (chat)"], blocked=not reached, why=" ".join(reached))
if s.internet("SearXNG reaches public 1.1.1.1:443", ptcp("searxng", "1.1.1.1", 443)):
    s.check("Open WebUI can't reach the internet", not ptcp("open-webui", "1.1.1.1", 443), "reached 1.1.1.1:443")
reached = [x for x, ok_ in (("node:10250", ptcp("searxng", node, 10250)), ("node:6443", ptcp("searxng", node, 6443)),
                           ("lab-gateway:8080", ptcp("searxng", f"lab-gateway.{P}.svc", 8080))) if ok_]
s.denial("SearXNG can't reach the node or lab-gateway", control=needs["searxng:8080"], blocked=not reached, why=" ".join(reached))
tip = s.out("-n", A, "get", "pod", "smoke-target", "-o", "jsonpath={.status.podIP}")
tgt = bool(tip) and s.tcp(ctl, tip, 443)
s.denial("SearXNG can't reach a private pod IP on 443", control=tgt, blocked=not ptcp("searxng", tip, 443),
         control_why="the target isn't reachable from the control pod")
cc = s.tcp(chat, "open-webui", 8080)
s.denial("an unlabelled pod has no path to Open WebUI, and a chat client none to SearXNG", control=cc,
         blocked=not s.tcp(none, "open-webui", 8080) and not s.tcp(chat, "searxng", 8080),
         control_why="the chat client can't reach Open WebUI")
# smoke-egress-ctl may send to both apps: CLOSED is their ingress rule (no header spoofing).
s.denial("Open WebUI's and SearXNG's ingress reject an unlabelled pod whose egress allows it", control=cc and tgt,
         blocked=not s.tcp(ctl, "open-webui", 8080) and not s.tcp(ctl, "searxng", 8080))
# Listener chat: smoke-egress-ctl may send to the proxy but lacks the label; smoke-chat-key has the
# label and a wrong key.
s.denial("an unlabelled pod can't connect to lab-gateway's listener chat", control=chatted,
         blocked=not s.tcp(ctl, f"lab-gateway.{P}.svc", 8080), control_why="Open WebUI's chat failed")
code, _ = s.curl(chat_key, GWURL + "/chat/completions", "-o", "/dev/null", "-H", "Authorization: Bearer not-the-chat-key",
                 "-H", "content-type: application/json", "-d", '{"model":"fast","messages":[{"role":"user","content":"ok"}]}')
s.denial("a pod with the chat label but a wrong key gets 401 on listener chat", control=chatted, blocked=code == 401,
         why=str(code), control_why="Open WebUI's chat failed")

# ---------------------------------------------------------------- one web search
# CI runners have internet (real results); a sandbox without it still proves the wiring.
code, d = api("POST", "/api/v1/retrieval/process/web/search", token, '{"queries":["kubernetes"]}')
urls = [u for u in (d.get("filenames", []) if isinstance(d, dict) else []) if str(u).startswith("http")]
if urls:
    s.ok(f"a real web search via SearXNG returns {len(urls)} result URLs")
elif code == 404 and "No results found from web search" in str(d):
    s.internet("a real web search via SearXNG returns result URLs", False, "Open WebUI reached SearXNG: no results")
else:
    s.bad("a web search via SearXNG answers", f"{code} {str(d)[:160]}")
s.flux_ready()
s.done()
