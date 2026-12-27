#!/usr/bin/env python3
"""Open WebUI (hosted chat) in agents (ADRs 0018, 0031).

A logged-out browser at code.lab (the public edge) signs in to realm contoso as Marta with her
password only; her Open WebUI token drives the API checks. Proven: Open WebUI's password sign-in,
sign-up and X-Forwarded-Email get no session; the chat defaults to the hosted contoso-assistant,
whose answer to "my absences" has only Marta's rows and whose /mcp call is traced as Marta; a
searching turn shows its step and a web_search entry (listener http's answer has neither); Open
WebUI can't connect to listener http (/mcp), the agent can; with her contoso session ended the agent
calls no tool; the chat offers only the hosted agents (a bare alias is refused); risky features and
built-in web search are off; chat history
survives a pod replacement; Marta's private Projects (a folder with instructions and a file): her project chat answers from the
file's text and her instructions reach the agent, a chat outside it doesn't, a file over 10 MB is refused, her folder and
file survive the pod replacement, and neither Ana nor platform-admin (no Open WebUI admin) can read them; one daily token budget per user spans OpenCode's listener and the
web chat (a throwaway user spends through contoso-assistant), and role platform-admin has none; listener web takes only
Open WebUI's tokens, and Open WebUI can't reach the keyed listener chat; Open WebUI reaches only what it needs and no internet.
Each hosted agent shows one On/Off menu per MCP server it uses (kept after the pod is replaced); Marta's chat with Contoso HR
Off answers "my absences" without a get_my_absences call, the default On calls it. Marta's thumbs-down is listed with only
its question and answer, Ana can't read it, and an old one is deleted. In Approvals Luis approves Marta's leave request, never his own."""
import datetime, json, os, re, sys, time, uuid
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import CODE, Browser, Contoso, Smoke, jload, secret_env, wait_until

A, P = "agents", "platform"
OW = "http://open-webui:8080"
GWURL = f"http://lab-gateway.{P}.svc.cluster.local:8082/v1"
MARTA = "marta@contoso.example"
BUDGET_USER = "smoke-budget-chat"
s = Smoke("platform/experience/open-webui")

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
# OpenCode's path (listener http), for the budget checks.
gwc = s.probe(P, "smoke-ow-gwclient", {"lab.ai/gateway-client": "true"}, image=s.CURL)
s.ready(chat, none, target, ctl, web, inet, gwc)
ct = Contoso(s, "ow")
ct_ok = ct.start([secret_env("PA", "keycloak-contoso-users", "platform-admin")])  # mints contoso tokens for another client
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


def gateway_spans(since, search=100, ip=None):
    """Attributes of lab-gateway's spans since `since` from Open WebUI's pod, or from `ip` (Jaeger v3
    API, OTLP JSON)."""
    iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = jload(s.raw("/api/v1/namespaces/observability/services/http:jaeger:16686/proxy/api/v3/traces"
                    f"?query.service_name=lab-gateway&query.start_time_min={iso(since - 60)}"
                    f"&query.start_time_max={iso(time.time() + 60)}&query.search_depth={search}"), {}) or {}
    ip, out = ip or ow_pod_ip(), []
    for r in (d.get("result") or {}).get("resourceSpans", []):
        for ss in r.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                a = {x["key"]: list(x["value"].values())[0] for x in sp.get("attributes", [])}
                if a.get("client.address") == ip and int(sp["startTimeUnixNano"]) >= int(since) * 10**9:
                    out.append(a)
    return out


agent_ip = lambda: s.out("-n", A, "get", "pods", "-l", "app=contoso-assistant", "-o", "jsonpath={.items[0].status.podIP}")
mcp_calls = lambda since: [a for a in gateway_spans(since, ip=agent_ip()) if a.get("mcp.method.name") == "tools/call"]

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
def sign_in(jar):
    """Marta signs in to Open WebUI through realm contoso in a new browser jar: (Open WebUI token or "",
    the step reached, the last response, the home page, the login form)."""
    token, step = "", "code.lab"
    br.new_jar(jar)
    home = br.get(jar, f"https://{CODE}/")
    r = br.follow(jar, br.get(jar, f"https://{CODE}/oauth/oidc/login"))
    f = r.form("password")
    if f and "/realms/contoso/" in f["action"]:
        step = "contoso password"
        r = br.follow(jar, br.submit(jar, "password", r, username="marta",
                                     password=s.secret("identity", "keycloak-contoso-users", "marta")))
    if step == "contoso password" and r.st == 302 and r.loc.startswith(f"https://{CODE}/oauth/oidc/callback?"):
        step, r = "callback", br.get(jar, r.loc)
        token = next((c.split(";")[0].split("=", 1)[1] for c in r.cookies if c.startswith("token=")), "")
    return token, step, r, home, f


token, step, r, home, f = sign_in("ow")
s.check("a logged-out browser at code.lab gets Open WebUI, whose sign-in is realm contoso's login page",
        home.st == 200 and "<title>Open WebUI" in home.body and bool(f) and "/realms/contoso/" in f["action"],
        f"home {home.brief()} / sign-in {r.brief()}")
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
# Before the agent turns: those end Marta's contoso session, and Open WebUI's model calls carry
# her (refreshed) token.
code, d = api("GET", "/api/models", token)
_, cfg = api("GET", "/api/config", token)
# Every hosted agent (platform/agent-runtime/hosted-agents, one <name>.json each) is a model too.
HOSTED = {f[:-5] for f in os.listdir(os.path.join(os.path.dirname(__file__), "..", "..", "agent-runtime", "hosted-agents", "manifests")) if f.endswith(".json")}  # slice-ok: generated, one per hosted agent
WF_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "..", "tenants", "contoso", "workflows")  # slice-ok: the names a deployed tenant adds to the menu
# Only a chat workflow is a chat model: a timer's or a webhook's runs as the runner's client.
HOSTED |= {"workflow-" + f[:-5] for f in os.listdir(WF_DIR) if f.endswith(".yaml") and re.search(r"^trigger: chat\s*$", open(os.path.join(WF_DIR, f)).read(), re.M)} | {"workflow-approvals"}
ids = " ".join(sorted(x["id"] for x in d.get("data", []))) if isinstance(d, dict) else str(d)[:80]
s.check("the chat offers only the hosted agents (default contoso-assistant): no bare alias",
        code == 200 and ids == " ".join(sorted(HOSTED)) and isinstance(cfg, dict)
        and cfg.get("default_models") == "contoso-assistant", f"{code} '{ids}', default {(cfg or {}).get('default_models')}")


def say(tok, model, message="Reply with one word: ok", controls=None, before=None):
    """(HTTP status, answer) of a non-streamed chat through Open WebUI's API; controls: the menu choices
    ({"<server>": "off"}) the chat picked for the model; before: the model's previous answer in the chat."""
    code, d = api("POST", "/api/chat/completions", tok, json.dumps(
        {"model": model, "stream": False, "messages": [*([{"role": "assistant", "content": before}] if before else []), {"role": "user", "content": message}],
         **({"params": {"model_controls": {model: controls}}} if controls else {})}))
    return code, (((d.get("choices") or [{}])[0].get("message") or {}).get("content") or "") if isinstance(d, dict) else str(d)[:120]


code, reply = say(token, "contoso-assistant")
chatted = code == 200 and reply.startswith("mock ")
bare = say(token, "fast")
s.denial("Marta's chat on the bare alias fast is refused; the same chat on contoso-assistant answers",
         control=chatted, blocked=bare[0] != 200 or not bare[1].startswith("mock "), why=f"{bare[0]} '{bare[1][:120]}'",
         control_why=f"contoso-assistant: {code} '{reply[:120]}'")


# ---------------------------------------------------------------- MCP server menus
def menus(models, model):
    """The On/Off menus (one per MCP server) Open WebUI offers on a model."""
    m = next((x for x in models.get("data", []) if x.get("id") == model), {}) if isinstance(models, dict) else {}
    return sorted((((m.get("info") or {}).get("params") or {}).get("model_controls") or {}))


code, models = api("GET", "/api/models", token)
want = {"contoso-assistant": ["atlassian", "contoso-coder", "contoso-hr", "web-search"], "contoso-coder": ["github", "penpot", "web-search"]}
s.check("the chat shows one menu per MCP server or sub-agent on each hosted agent: Jira/Confluence, HR, web search "
        "and contoso-coder on contoso-assistant; GitHub, Penpot and web search on contoso-coder",
        code == 200 and {m: menus(models, m) for m in want} == want, f"{code} {({m: menus(models, m) for m in want})}")
hr_q = "Use get_my_absences."
abs_rows = lambda text: " ".join(sorted(set(re.findall(r"ABS-\d+", text)), key=lambda x: int(x[4:]))) or "none"
# Marta's rows: her three in the fake data, plus any a workflow booked for her (the hosted-agents smoke may run first),
# and none of another employee's.
OTHERS = {f"ABS-{n}" for n in range(4, 11)}
martas = lambda text: {"ABS-1", "ABS-2", "ABS-3"} <= set(re.findall(r"ABS-\d+", text)) and not OTHERS & set(re.findall(r"ABS-\d+", text))
t_menu = time.time()
_, hr_off = say(token, "contoso-assistant", hr_q, {"contoso-hr": "off"})
_, hr_on = say(token, "contoso-assistant", hr_q)
hr_calls = wait_until(lambda: [a for a in mcp_calls(t_menu) if a.get("gen_ai.tool.name") == "get_my_absences"], 45, step=3) or []
s.denial("Marta's chat with Contoso HR Off answers without calling get_my_absences; with the default On it is called",
         control=martas(hr_on) and len(hr_calls) >= 1,
         blocked=abs_rows(hr_off) == "none" and len(hr_calls) == 1,
         why=f"Off: rows {abs_rows(hr_off)} '{hr_off[-80:]}'; {len(hr_calls)} get_my_absences calls for both chats",
         control_why=f"On: rows {abs_rows(hr_on)} '{hr_on[-80:]}', {len(hr_calls)} calls")


# ---------------------------------------------------------------- Projects (private folders)
NOTE = "Project note: the VPN pilot codename is KESTREL-7731."
PREF = "Answer in Spanish."
bearer = lambda tok: ["-H", f"Authorization: Bearer {tok}"]


def upload(tok, name, text="", megabytes=0):
    """(status, file id) of an upload of one text file by the chat client (a `megabytes` of 'a' if set)."""
    s.sh(chat, 'if [ "$3" -gt 0 ]; then head -c "$(($3 * 1048576))" /dev/zero | tr "\\0" a > "/tmp/$1"; else printf "%s" "$2" > "/tmp/$1"; fi',
         name, text, str(megabytes))
    code, out = s.curl(chat, OW + "/api/v1/files/?process=true&process_in_background=false", *bearer(tok), "-F", f"file=@/tmp/{name}", timeout=120)
    d = jload(out, {})
    return code, (d.get("id", "") if isinstance(d, dict) else "")


proj = {"folder": "", "file": ""}
if signed_in:
    fcode, fid = upload(token, "smoke-ow-note.txt", NOTE)
    code, d = api("POST", "/api/v1/folders/", token, json.dumps({"name": "smoke-ow-project"}))
    proj["folder"] = d.get("id", "") if isinstance(d, dict) and code == 200 else ""
    if proj["folder"] and fcode == 200 and fid:
        proj["file"] = fid
        api("POST", f"/api/v1/folders/{proj['folder']}/update", token, json.dumps(
            {"data": {"system_prompt": PREF, "files": [{"type": "file", "id": fid, "name": "smoke-ow-note.txt"}]}}))
    s.on_exit(lambda: [api("DELETE", f"/api/v1/folders/{proj['folder']}", token) if proj["folder"] else None,
                       api("DELETE", f"/api/v1/files/{proj['file']}", token) if proj["file"] else None])


def project_chat(folder, message="What is the VPN pilot codename?"):
    """(status, answer) of a chat turn on contoso-assistant in a saved chat inside `folder` (none: outside any).
    A turn in a saved chat needs its answer's message id (409 without); Open WebUI runs it in the
    background and saves the answer in the chat under that id."""
    code, d = api("POST", "/api/v1/chats/new", token, json.dumps(
        {"chat": {"title": "smoke-ow-project", "messages": []}, **({"folder_id": folder} if folder else {})}))
    cid = d.get("id", "") if isinstance(d, dict) else ""
    if code != 200 or not cid:
        return code, f"no chat: {str(d)[:100]}"
    chats.append(cid)
    mid = str(uuid.uuid4())
    code, d = api("POST", "/api/chat/completions", token, json.dumps(
        {"model": "contoso-assistant", "stream": False, "chat_id": cid, "id": mid,
         "messages": [{"role": "user", "content": message}]}))
    if code != 200:
        return code, str(d)[:120]
    def saved():
        c = api("GET", f"/api/v1/chats/{cid}", token)[1]
        m = (((c.get("chat") or {}).get("history") or {}).get("messages") or {}).get(mid) if isinstance(c, dict) else None
        return m if isinstance(m, dict) and m.get("done") is True else None
    msg = wait_until(saved, 60) or {}
    return code, str(msg.get("content", "")) or f"no saved answer: {str(d)[:100]}"


if not proj["file"]:
    s.skip("Marta's project chat answers from the project's file", "control: the project or its file couldn't be created")
    in_project = False
else:
    code, inside = project_chat(proj["folder"])
    code0, outside = project_chat("")
    in_project = s.check("Marta's chat in her project gets the project's file text and her instructions reach the agent; the same chat outside it gets neither",
                         code == 200 and "KESTREL-7731" in inside and f"(preferences: {PREF})" in inside
                         and code0 == 200 and "KESTREL" not in outside and "preferences" not in outside,
                         f"inside {code}: {inside[-160:]}; outside {code0}: {outside[-160:]}")
big = upload(token, "smoke-ow-big.txt", megabytes=11) if signed_in else (0, "")
if big[1]:
    api("DELETE", f"/api/v1/files/{big[1]}", token)
s.denial("a file over 10 MB is refused by Open WebUI; the project's small file was accepted", control=bool(proj["file"]),
         blocked=big[0] == 413 and not big[1], why=f"upload answered {big[0]}")


def turn(title, message="What are my absences?"):
    """A chat turn as the signed-in user through the edge on model contoso-assistant: the hosted agent
    calls /mcp and model coder (the e2e mock calls the tool named in the message). Returns (saved
    chat text, done, the saved answer message)."""
    auth = ["-H", "content-type: application/json", "-H", f"Authorization: Bearer {token}"]
    r = br.get("ow", *auth, "-d", '{"chat":{"title":"%s","messages":[]}}' % title, f"https://{CODE}/api/v1/chats/new")
    cid = (r.json() or {}).get("id", "") if isinstance(r.json(), dict) else ""
    if not re.fullmatch(r"[0-9a-f-]{36}", cid):
        return "no chat: " + r.brief(), False
    chats.append(cid)
    mid = str(uuid.uuid4())
    body = ('{"model":"contoso-assistant","stream":true,"chat_id":"%s","id":"%s",'
            '"messages":[{"role":"user","content":"%s"}]}' % (cid, mid, message))
    br.get("ow", "-o", "/dev/null", *auth, "-d", body, f"https://{CODE}/api/chat/completions", timeout=150)
    saved = None
    for _ in range(30):
        saved = br.get("ow", *auth, f"https://{CODE}/api/v1/chats/{cid}")
        msg = (((saved.json() or {}).get("chat") or {}).get("history") or {}).get("messages", {}).get(mid, {}) \
            if isinstance(saved.json(), dict) else {}
        if msg.get("done") is True:
            return saved.body, True, msg
        time.sleep(2)
    return (saved.body if saved else ""), False, {}


rows = lambda text: " ".join(sorted(set(re.findall(r"ABS-\d+", text)), key=lambda x: int(x[4:]))) or "none"
if not signed_in:
    s.skip("chat turns on the hosted agent as Marta", "control: no signed-in user")
    one = False
else:
    t0 = time.time()
    text, done, _ = turn("smoke-ow-agent")
    # An earlier chat's call can still arrive after t0: wait for this turn's tool.
    callers = lambda: [(a.get("gen_ai.tool.name"), a.get("enduser.pseudo.id")) for a in mcp_calls(t0)]
    wait_until(lambda: any(tool == "get_my_absences" for tool, _ in callers()), 45, step=3)
    who = callers()
    one = s.check("a web chat on contoso-assistant answers 'my absences' with only Marta's rows; the agent's /mcp call "
                  "is traced as Marta", martas(text) and bool(marta_id) and ("get_my_absences", marta_id) in who,
                  f"rows '{rows(text)}', spans {who}: {text[-120:]}")
    # Listener web asks the agent for the web chat's display: step status (Open WebUI saves it as
    # statusHistory) and one tool entry per call in the answer, with no tool result.
    ask = "Use web_search for: VPN outage news"
    _, _, msg = turn("smoke-ow-tools", ask)
    content, steps = str(msg.get("content", "")), [h.get("description", "") for h in msg.get("statusHistory") or []]
    entries = re.findall(r'<details type="tool_calls"[^>]*name="([^"]+)"', content)
    shown = s.check("a web chat turn that searches shows its step ('Searching: …') and one web_search entry, without the result",
                    entries == ["web_search"] and any(x.startswith("Searching: ") for x in steps)
                    and "result=" not in content, f"entries {entries}, steps {steps}: {content[:200]}")
    if ct_ok:
        body = json.dumps({"model": "contoso-assistant", "stream": True, "messages": [{"role": "user", "content": ask}]})
        code, out = s.curl(gwc, f"http://lab-gateway.{P}.svc.cluster.local/v1/chat/completions", "-N", "-X", "POST",
                           "-H", f"Authorization: Bearer {ct.mint('marta')}", "-H", "content-type: application/json",
                           "-d", body, timeout=90)
        s.denial("the same request on listener http (OpenCode's path) gets a plain answer: no status, no tool entries",
                 control=shown, blocked=code == 200 and "[DONE]" in out and "<details" not in out and '"event"' not in out,
                 why=f"HTTP {code}: {out[:200]}")
    if one:
        # Marta's contoso session ends; her token is due for refresh and can't be refreshed.
        kca("create", f"users/{marta_id}/logout", "-b", "{}")
        t1 = time.time()
        text, done, _ = turn("smoke-ow-ended")
        time.sleep(10)  # the gateway's spans reach Jaeger within seconds (the first turn's did)
        n = len(mcp_calls(t1))
        s.check("with Marta's contoso session ended the turn gets no rows and the agent makes no /mcp call",
                rows(text) == "none" and n == 0, f"rows '{rows(text)}', {n} tools/call spans from the agent")
    else:
        s.skip("an ended session", "control: the first agent turn failed")

# ---------------------------------------------------------------- features off
off = ["enable_code_execution", "enable_code_interpreter", "enable_direct_connections", "enable_community_sharing",
       "enable_image_generation", "enable_signup", "enable_login_form", "enable_version_update_check", "enable_tools",
       "enable_functions", "enable_memories", "enable_automations", "enable_api_keys", "auth_trusted_header"]
feat = (cfg or {}).get("features", {}) if isinstance(cfg, dict) else {}
on = [f for f in off if feat.get(f) is not False]
s.check("code execution, direct connections, sharing, sign-up, tools/functions, API keys, the trusted header and "
        "built-in web search are off", not on and feat.get("enable_web_search") is False, f"on: {on}, web search {feat.get('enable_web_search')}")

# ---------------------------------------------------------------- history on the PVC
code, d = api("POST", "/api/v1/chats/new", token, '{"chat":{"title":"smoke-ow-keep","messages":[]}}') if s.full else (0, "")
cid = d.get("id", "") if isinstance(d, dict) else ""
if not s.full:
    s.skip("chats, menus and projects survive a pod replacement", "waits ~1 min; full tier: SMOKE_FULL=1")
elif code != 200 or not cid:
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
    # Open WebUI lists the gateway's models with the user's own sign-in, and Marta's ended above: she signs in again.
    code, models = api("GET", "/api/models", sign_in("ow-again")[0])
    s.check("the menus are still on the hosted agents after the pod is replaced",
            code == 200 and {m: menus(models, m) for m in want} == want, f"{code} {({m: menus(models, m) for m in want})}")
    if proj["file"]:
        fc, fd = api("GET", f"/api/v1/folders/{proj['folder']}", token)
        cc_, cd = api("GET", f"/api/v1/files/{proj['file']}/data/content", token)
        s.check("Marta's project, its instructions and its file are still there after the pod is replaced",
                fc == 200 and (fd.get("data") or {}).get("system_prompt") == PREF and cc_ == 200 and NOTE in str(cd),
                f"folder {fc}, file {cc_}: {str(fd)[:100]} {str(cd)[:100]}")

# ---------------------------------------------------------------- network
def ptcp(app, host, port):
    """True if the app's own pod connects (its image has python3)."""
    return s.k("-n", A, "exec", "deploy/" + app, "--", "python3", "-c",
               "import socket, sys\ns = socket.socket(); s.settimeout(5)\n"
               "try: s.connect((sys.argv[1], int(sys.argv[2]))); print('OPEN')\nexcept Exception: print('CLOSED')",
               host, str(port))[1].endswith("OPEN")


node = s.out("get", "nodes", "-o", "jsonpath={.items[0].status.addresses[?(@.type==\"InternalIP\")].address}")
needs = {"lab-gateway:8082 (web)": ptcp("open-webui", f"lab-gateway.{P}.svc", 8082),
         "keycloak:8080": ptcp("open-webui", "keycloak.identity.svc", 8080)}
s.check("Open WebUI reaches what it needs: lab-gateway's listener web, Keycloak", all(needs.values()), str(needs))
s.denial("Open WebUI can't connect to lab-gateway's listener http (/mcp); the hosted agent can",
         control=one and ptcp("contoso-assistant", f"lab-gateway.{P}.svc", 80),
         blocked=not ptcp("open-webui", f"lab-gateway.{P}.svc", 80),
         control_why="the agent's chat turn failed or it can't connect")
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
                         "-H", "content-type: application/json", "-d", '{"model":"contoso-assistant","messages":[{"role":"user","content":"ok"}]}')[0]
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
                                  password=ct.passwords.get(user) or s.secret("identity", "keycloak-contoso-users", user)))
    if r.st != 302 or not r.loc.startswith(f"https://{CODE}/oauth/oidc/callback?"):
        return ""
    return next((c.split(";")[0].split("=", 1)[1] for c in br.get(user, r.loc).cookies if c.startswith("token=")), "")


def gw_http(tok, message, model="contoso-assistant"):
    """(status, reply) of a model call on lab-gateway's listener http (OpenCode's path), from a gateway client."""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": message}]})
    code, out = s.curl(gwc, f"http://lab-gateway.{P}.svc.cluster.local/v1/chat/completions", "-X", "POST",
                       "-H", f"Authorization: Bearer {tok}", "-H", "content-type: application/json", "-d", body, timeout=60)
    try:
        return code, (jload(out, {}) or {})["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return code, ""


chat_seen = ""  # status and start of the last web_chat() reply, for failure messages


def web_chat(tok):
    """(served, refused by the gateway's rate limit) for a web chat call on contoso-assistant."""
    global chat_seen
    code, reply = say(tok, "contoso-assistant")
    chat_seen = f"{code} {reply[:200]}"
    return code == 200 and reply.startswith("mock "), code == 429 or "rate limit" in reply.lower() or " 429" in reply


# An employee (no developer role: no raw alias) spends their whole day (the e2e budget is 20000) through
# contoso-assistant on OpenCode's listener.
spender_cli = ct.mint(BUDGET_USER) if ct_ok and ct.add_user(BUDGET_USER, ["employee"]) else ""
spender, marta = signin(BUDGET_USER) if spender_cli else "", signin("marta")
spent = bool(spender_cli) and gw_http(spender_cli, "spend 20000 tokens")[0] == 200
after = gw_http(spender_cli, "ok")[0] if spent else 0
s.check("a user past their daily token budget on listener http (OpenCode's path): the next model call there gets 429",
        spent and after == 429, f"spent={spent}, then {after}")
marta_chats = bool(spender and marta) and web_chat(marta)[0]
marta_seen = chat_seen
s.denial("the web chat refuses that user's model calls too (one budget per user across OpenCode and the web)",
         control=marta_chats, blocked=after == 429 and web_chat(spender) == (False, True), why=chat_seen,
         control_why=f"signed in {bool(spender)}, {bool(marta)}; Marta's web chat: {marta_seen}")

# ---------------------------------------------------------------- platform-admin: a plain user with no budget
ana, pa = signin("ana"), signin("platform-admin")
pa_role = (api("GET", "/api/v1/auths/", pa)[1] or {}).get("role") if pa else None
reads = lambda tok: (api("GET", f"/api/v1/folders/{proj['folder']}", tok)[0], api("GET", f"/api/v1/files/{proj['file']}/data/content", tok)[0])
mine = reads(token) if proj["file"] else (0, 0)
# Sharing is off: granting Ana access is refused, and her reads stay refused.
share = api("POST", f"/api/v1/folders/{proj['folder']}/access/update", token, json.dumps(
    {"access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]}))[0] if proj["file"] else 0
s.denial("Marta's project and its file are private: Ana's and platform-admin's reads (platform-admin is a plain user, not an Open WebUI admin) get 404",
         control=mine == (200, 200) and bool(ana and pa), blocked=pa_role == "user" and share != 200 and reads(ana) == (404, 404) and reads(pa) == (404, 404),
         why=f"platform-admin's role {pa_role}, sharing {share}, Ana {reads(ana) if ana else None}, platform-admin {reads(pa) if pa else None}",
         control_why=f"Marta's own reads {mine} or a sign-in failed")
# Past the users' daily budget (20000 in e2e) in one call; BUDGET_USER, past theirs above, is refused.
# platform-admin's contoso token for listener http (the web chat has no alias to spend on).
pa_cli = ct_ok and (jload(ct._sh('curl -sS -m 30 -d grant_type=password -d client_id="$1" -d scope=openid --data-urlencode '
                                 'username=platform-admin --data-urlencode "password=$PA" '
                                 '"$KC/realms/contoso/protocol/openid-connect/token"', f"smoke-gw-{ct.tag}"), {}) or {}).get("access_token", "")
pa_spent = bool(pa and pa_cli) and gw_http(pa_cli, "spend 30000 tokens", "fast")[0] == 200
pa_after = web_chat(pa) if pa_spent else (False, False)
user_now = web_chat(spender) if spender else (False, False)
s.check("platform-admin past the users' daily token budget still gets model answers (a user past theirs gets 429)",
        pa_after == (True, False) and user_now == (False, True), f"spent={pa_spent}, then {pa_after}; the user {user_now}: {chat_seen}")

# ---------------------------------------------------------------- Approvals: people decide on workflow runs in the chat
luis = signin("luis")
LEAVE, APPROVALS = "workflow-leave-request", "workflow-approvals"
day = lambda n: f"2027-04-0{n}"
waits = lambda tok, n: (re.search(r"run ([0-9a-f]{8})", say(tok, LEAVE, f"Leave from {day(n)} to {day(n)} please")[1]) or [None, "none"])[1]
run_id, own_id = waits(marta, 6), waits(luis, 7)
listed = say(luis, APPROVALS, "hi")[1]
unseen = say(luis, APPROVALS, f"approve {run_id}")[1]
own = say(luis, APPROVALS, f"approve {own_id}", before=f"run `{own_id}`")[1]
norole = say(marta, APPROVALS, f"approve {run_id}", before=listed)[1]
ana_sees = say(ana, APPROVALS, "hi")[1]
decided = say(luis, APPROVALS, f"approve {run_id}", before=listed)[1]
histories = [say(t, APPROVALS, "hi")[1] for t in (luis, marta)]
in_chat = s.check("Luis sees Marta's leave request in the chat's Approvals and approves it there: it is booked, and in both their histories",
                  f"`{run_id}`" in listed and "- book (tool book_absence): done" in decided and all(day(6) in h for h in histories),
                  f"listed {listed[:200]}; decided {decided[:200]}; histories {[h[-120:] for h in histories]}")
s.denial("in Approvals Luis can't approve his own request or one the chat hasn't shown him, Marta (no manager) can't approve, and Ana sees neither request",
         control=in_chat, blocked=own_id not in listed.split("**Your history")[0] and "own request" in own and "Nothing decided" in unseen
         and "Not available to you" in norole and "Waiting for you (0)" in ana_sees and day(6) not in ana_sees and day(7) not in ana_sees,
         why=f"own {own[:120]}; unseen {unseen[:80]}; Marta {norole[:120]}; Ana {ana_sees[:120]}")

# ---------------------------------------------------------------- ratings (the thumbs under an answer)
def rate(question, comment):
    """(status, id) of Marta's thumbs-down, sent as the chat page does: with a copy of the whole chat."""
    said = [("user", "smoke earlier question"), ("assistant", "smoke earlier answer"), ("user", question), ("assistant", "smoke bad answer")]
    msgs = {f"m{i}": {"id": f"m{i}", "parentId": f"m{i - 1}" if i else None, "role": r, "content": c} for i, (r, c) in enumerate(said)}
    code, d = api("POST", "/api/v1/evaluations/feedback", token, json.dumps(
        {"type": "rating", "data": {"rating": -1, "model_id": "contoso-assistant", "reason": "other", "comment": comment},
         "meta": {"message_id": "m3"}, "snapshot": {"chat": {"chat": {"history": {"messages": msgs}}}}}))
    return code, d.get("id", "") if isinstance(d, dict) else ""


in_ow = lambda *cmd: s.k("-n", A, "exec", "deploy/open-webui", "-c", "open-webui", "--", "python3", *cmd)[1]
listed = lambda: in_ow("/seed/ratings.py", "list")
(rcode, new), (_, old) = rate("smoke rated question", "smoke comment"), rate("smoke old question", "")
s.on_exit(lambda: [api("DELETE", f"/api/v1/evaluations/feedback/{r}", token) for r in (new, old) if r])
seen = listed()
rated = s.check("Marta's thumbs-down is listed with its question, answer and comment, and without the rest of her chat",
                bool(new) and all(x in seen for x in (new, "smoke rated question", "smoke bad answer", "smoke comment")) and "smoke earlier" not in seen,
                f"{rcode}: {seen[-300:]}")
read = lambda tok: api("GET", f"/api/v1/evaluations/feedback/{new}", tok)[0]
s.denial("Ana can't read Marta's rating; Marta can", control=bool(new and ana) and read(token) == 200, blocked=read(ana) == 404, why=f"Ana {read(ana)}")
in_ow("-c", "import sqlite3, sys; c = sqlite3.connect('/app/backend/data/webui.db', timeout=30); "
      "c.execute('UPDATE feedback SET updated_at = updated_at - 31 * 86400 WHERE id = ?', sys.argv[1:]); c.commit()", old)
in_ow("/seed/ratings.py", "expire")
seen = listed()
s.check("a rating older than 30 days is deleted, a new one stays", rated and bool(old) and old not in seen and new in seen, seen[-300:])

# ---------------------------------------------------------------- nightly backup and restore (last: it restarts Open WebUI)
saved, blog = s.backup("agents", "open-webui", "full") if mine == (200, 200) else (False, "Marta can't read her project")
for path in ("folders/" + proj["folder"], "files/" + proj["file"]):
    api("DELETE", "/api/v1/" + path, token) if saved else None
gone = saved and 200 not in reads(token)
rc, rlog = s.restore("open-webui") if gone else (1, "not run")
back = wait_until(lambda: reads(token) == (200, 200), 120, step=5) if rc == 0 else False
s.check("Marta's project and its file, deleted after the backup, are back after scripts/restore.sh open-webui", bool(back),
        f"saved {saved}: {blog[-120:]}; deleted {gone}; restore exit {rc}: {rlog[-300:]}")

s.flux_ready()
s.done()
