#!/usr/bin/env python3
"""/mcp on lab-gateway (ADRs 0019, 0020, 0025): one MCP endpoint federating the Rovo stand-in,
contoso-hr and web-search (GitHub's tools are contoso-coder's: platform/hosted-agents). The gateway injects the Rovo credential (a client's Authorization never
reaches upstream) and binds every call to the configured site; clients can't bypass it; tools/list
and tools/call follow the read-only allowlist (a workflow's own write tool aside) and the caller's roles (platform-admin lists every
person's tool); contoso-hr gets an exchanged token (it rejects the gateway token) and its outage
doesn't take Rovo down; a revoked role is
gone after a token refresh; the unattended jira-digest agent's own client-credentials token gets
only its two Jira tools; a workflow's own identity books an absence through it that no person's token lists or calls; MCP spans carry the tool and the caller's pseudonymous id, never
arguments, results, credentials or the user's name; every call leaves one metadata-only audit
record (allow or deny, the allowlist's refusals included). A Kustomization without the site config
applies nothing."""
import json, os, re, secrets, subprocess, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, jwt_claims, secret_env, wait_until

P, O, F = "platform", "observability", "flux-system"
HERE = os.path.dirname(os.path.abspath(__file__))
URL = f"http://lab-gateway.{P}.svc/mcp"
MOCK = f"http://rovo-mcp-mock.{P}.svc:8080"
HR_URL = "http://contoso-hr.tools.svc.cluster.local:8080/mcp"
MOCK_TOOLS = {"atlassianUserInfo", "createJiraIssue", "editJiraIssue", "getConfluenceContent", "getJiraIssue",
              "searchConfluence", "searchJiraIssuesUsingJql"}  # e2e/mock.js
HR_TOOLS = {"get_my_absences", "get_salary_bands", "get_team_absences"}
WF_TOOLS = {"list_pending_approvals", "my_runs", "approve", "reject"}  # the workflow runner's (platform/hosted-agents proves them)
WRITE_TOOLS = ["createJiraIssue", "editJiraIssue"]  # the stand-in's write tools, never allowed
# The catalog's tools and the roles that may call each (catalog/mcp/*.yaml): every expected tool set below.
ROLES = jload(subprocess.run([sys.executable, os.path.join(HERE, "..", "..", "catalog", "mcp.py"), "--roles"],
                             capture_output=True, text=True).stdout, {}) or {}
ROLES = {t: r for t, r in ROLES.items() if t not in WF_TOOLS}
FAKE_SITE = re.search(r"cloudId: *([0-9a-f-]+)", open(os.path.join(HERE, "e2e", "lab-settings.yaml")).read()).group(1)
FAKE_AUTH = re.search(r'authorization: "Basic (.*)"', open(os.path.join(HERE, "e2e", "secrets.yaml")).read()).group(1)
s = Smoke("platform/rovo-mcp")

c = s.probe(P, "smoke-mcp-client", {"lab.ai/gateway-client": "true"}, image=s.CURL)
direct = s.probe(P, "smoke-mcp-direct", {"smoke-role": "mcp-direct"}, image=s.CURL)  # e2e/: may reach the stand-in
s.ready(c, direct)
ct = Contoso(s, "rovo-mcp")
if not ct.start([secret_env("JD", "jira-digest-agent-client", "client-secret"),
                 secret_env("PA", "keycloak-contoso-users", "platform-admin")]):
    s.bad("smoke clients for Marta's tokens in realm contoso", "couldn't create them")


def post(url, sid, body, token=None, src=c, headers=()):
    """(status, session id, JSON-RPC message or None) of an MCP POST (JSON body or the last SSE data:)."""
    auth = []
    if url == URL:
        tok = ct.token() if token is None else token
        auth = ["-H", f"authorization: Bearer {tok}"] if tok else []
    sid_h = ["-H", f"mcp-session-id: {sid}"] if sid else []
    rc, out = s.sh(src, 'u="$1"; shift; curl -sS -m 10 -D - -H "content-type: application/json" '
                        '-H "accept: application/json, text/event-stream" "$@" --data-binary @- "$u"',
                   url, *sid_h, *auth, *headers, input=body, timeout=60)
    raw = out.replace("\r", "")
    head, _, rest = raw.partition("\n\n")
    while head.startswith("HTTP/") and rest.startswith("HTTP/"):  # 100 Continue
        head, _, rest = rest.partition("\n\n")
    lines = head.split("\n")
    status = int(lines[0].split()[1]) if lines[0].startswith("HTTP/") and len(lines[0].split()) > 1 else 0
    new_sid = next((l.split(":", 1)[1].strip() for l in lines[1:] if l.lower().startswith("mcp-session-id:")), "")
    data = [l[5:].strip() for l in rest.split("\n") if l.startswith("data:")]
    return status, new_sid, jload(data[-1] if data else rest.strip())


INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                   "capabilities": {}, "clientInfo": {"name": "lab-smoke", "version": "0"}}})
LIST = '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
call = lambda tool, args: json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": tool, "arguments": args}})


def session(token=None, headers=()):
    """initialize + notifications/initialized; returns (session id, initialize answer)."""
    st, sid, msg = post(URL, "", INIT, token, headers=headers)
    post(URL, sid, '{"jsonrpc":"2.0","method":"notifications/initialized"}', token)
    return sid, (st, msg)


def tools(token=None):
    sid, _ = session(token)
    msg = post(URL, sid, LIST, token)[2]
    try:
        return {t["name"] for t in msg["result"]["tools"]} - WF_TOOLS, msg
    except (KeyError, TypeError):
        return set(), msg


def run(tool, args, token=None, headers=()):
    sid, _ = session(token)
    return post(URL, sid, call(tool, args), token, headers=headers)


def text(msg):
    """A tools/call reply's text, or "error: <message>"."""
    try:
        return "error: " + msg["error"]["message"] if "error" in msg else " ".join(x.get("text", "") for x in msg["result"]["content"])
    except (KeyError, TypeError):
        return ""


def rows(msg):
    """The rows of a successful contoso-hr result, else None."""
    try:
        r = msg["result"]
        return None if r.get("isError") else (r["structuredContent"]["result"] if "structuredContent" in r else json.loads(r["content"][0]["text"]))
    except (KeyError, TypeError, IndexError, ValueError):
        return None


gw_denied = lambda msg: "unknown resource" in text(msg) and "result" not in (msg or {})  # the gateway, not contoso-hr


def jtrace(tid, want='"gen_ai.tool.name"'):
    t = {}
    for _ in range(20):
        t = jload(s.raw(f"/api/v1/namespaces/{O}/services/http:jaeger:16686/proxy/api/traces/{tid}"), {}) or {}
        if want in json.dumps(t):
            break
        time.sleep(3)
    return t


def tool_spans(t):
    try:
        return [{x["key"]: x["value"] for x in sp.get("tags", [])} for sp in t["data"][0]["spans"]]
    except (KeyError, IndexError, TypeError):
        return []


# ---------------------------------------------------------------- federation and credential
listed, msg = tools()
sid0, (st, init) = session()
s.check("initialize + tools/list on /mcp return the stand-in's, contoso-hr's and web-search's tools, unprefixed",
        st == 200 and init and "serverInfo" in json.dumps(init) and {"getJiraIssue", "searchJiraIssuesUsingJql"} <= listed
        and listed <= MOCK_TOOLS | HR_TOOLS | {"web_search", "web_fetch"}, f"{st} {sorted(listed)}")
tid, canary = secrets.token_hex(16), "CANARY-ARG-4711"
st, _, msg = run("searchJiraIssuesUsingJql", {"jql": f"project = ITS AND text ~ {canary}"},
                 headers=("-H", f"traceparent: 00-{tid}-{secrets.token_hex(8)}-01"))
# The stand-in answers 401 unless it gets the Secret's value, and rejects a foreign one directly.
called = s.check("tools/call through /mcp reaches the stand-in with the Secret's credential, not the client's Bearer token",
                 text(msg) == "mock searchJiraIssuesUsingJql auth-ok", f"{st} {text(msg)[:160]}")
dst = post(MOCK + "/v2/mcp", "", INIT, src=direct, headers=("-H", "Authorization: Basic Zm9vOmJhcg=="))[0]
s.check("the stand-in itself rejects a foreign Authorization (the control for the check above)", dst == 401, str(dst))
code, _ = s.curl(c, MOCK + "/v2/mcp", "-o", "/dev/null", timeout=5)
s.denial("gateway clients can't reach the upstream directly", control=dst == 401, blocked=code == 0, why=f"HTTP {code}",
         control_why="the direct probe can't reach the stand-in")

# ---------------------------------------------------------------- traces: metadata only
claims = jwt_claims(ct.token())
pii = [claims[k] for k in ("preferred_username", "email", "name", "given_name", "family_name") if claims.get(k)]
if not called:
    s.skip("the MCP span", "control: the tools/call failed")
else:
    t = jtrace(tid)
    sp = [x for x in tool_spans(t) if "gen_ai.tool.name" in x]
    s.check("the call's span names the tool and the MCP method",
            bool(sp) and (sp[0].get("gen_ai.tool.name"), sp[0].get("mcp.method.name")) == ("searchJiraIssuesUsingJql", "tools/call"),
            str(sp[:1])[:200])
    leaks = [x for x in (canary, "auth-ok", FAKE_AUTH, "fake-token", FAKE_SITE) if x in json.dumps(t)]
    s.check("the trace holds neither the arguments, the result, the credential nor the site", not leaks, str(leaks))
    s.denial("the MCP span carries the caller's pseudonymous id (the token's sub) and none of their name or email",
             control=re.fullmatch(r"[0-9a-f-]{36}", claims.get("sub", "")) is not None and len(pii) >= 2,
             blocked=bool(sp) and sp[0].get("enduser.pseudo.id") == claims.get("sub")
             and not [v for v in pii if v.lower() in json.dumps(t).lower()],
             why=f"id {sp[0].get('enduser.pseudo.id') if sp else None}", control_why="Marta's token has no UUID sub or no name")
    tid2, err = secrets.token_hex(16), "CANARY-ERR-4712"
    st, _, msg = run("searchJiraIssuesUsingJql", {"jql": f"FAIL {err}"}, headers=("-H", f"traceparent: 00-{tid2}-{secrets.token_hex(8)}-01"))
    t2 = jtrace(tid2)
    s.denial("an upstream error that echoes the arguments isn't in the trace",
             control=err in text(msg) and any("gen_ai.tool.name" in x for x in tool_spans(t2)), blocked=err not in json.dumps(t2),
             control_why="no echoed error or no span")

# ---------------------------------------------------------------- allowlist and roles
calls = lambda: jload(s.curl(direct, MOCK + "/calls", timeout=5)[1], {}) or {}
before = calls()
for tool in WRITE_TOOLS:
    st, _, msg = run(tool, {"jql": "project = ITS"})
    s.check(f"tools/call {tool} is denied", "auth-ok" not in text(msg) and (text(msg).startswith("error:") or st >= 400),
            f"{st} {text(msg)[:120]}")
run("getJiraIssue", {"issueIdOrKey": "ITS-1"})  # control: an allowed call is counted
after = calls()
delta = lambda tool: after.get(tool, 0) - before.get(tool, 0)
s.denial("the stand-in recorded no call of a write tool", control=delta("getJiraIssue") >= 1,
         blocked=all(delta(t) == 0 for t in WRITE_TOOLS), why=str({t: delta(t) for t in WRITE_TOOLS}),
         control_why="its counter missed the allowed getJiraIssue call")
with_write = subprocess.run(["sed", 's/"searchJiraIssuesUsingJql"/"searchJiraIssuesUsingJql", "createJiraIssue"/',
                             os.path.join(HERE, "manifests", "tool-allowlist.yaml")], capture_output=True, text=True).stdout
chk = lambda *a, **kw: subprocess.run([os.path.join(HERE, "check-allowlist.sh"), *a], capture_output=True, text=True, **kw).returncode
tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"allowlist-{os.getpid()}.yaml")
open(tmp, "w").write(with_write)
s.denial("the allowlist's static check rejects a write tool", control=chk() == 0 and "createJiraIssue" in with_write,
         blocked=chk(tmp) != 0, control_why="the real allowlist fails the check")
os.remove(tmp)
st, _, msg = run("get_my_absences", {})
mine = rows(msg)
hr_ok = s.check("tools/call get_my_absences through /mcp returns Marta's rows only",
                mine is not None and {r["employee"] for r in mine} == {"marta"}, f"{st} {str(msg)[:160]}")
ana, luis = ct.mint("ana"), ct.mint("luis")
# Each user lists exactly the catalog's tools for the roles in their token; a catalog edit needs no
# change here. Every tool Marta lacks is denied for her at the gateway, and served to a user who has it.
users = {"marta": ct.token(), "ana": ana, "luis": luis}
roles = {u: set((jwt_claims(t).get("realm_access") or {}).get("roles", [])) for u, t in users.items()}
want = {u: {tool for tool, rs in ROLES.items() if roles[u] & set(rs)} for u in users}
got = {u: tools(t)[0] for u, t in users.items()}
s.check("Marta, Ana and Luis each list exactly the catalog's tools for the roles in their token",
        bool(ROLES) and got == want, "; ".join(f"{u}: +{sorted(got[u] - want[u])} -{sorted(want[u] - got[u])}" for u in users))
s.check("every catalog tool's roles match one of Marta, Ana or Luis (no role left unproven)",
        bool(ROLES) and set(ROLES) == set().union(*want.values()), str(sorted(set(ROLES) - set().union(*want.values()))))
others = sorted(set(ROLES) - want["marta"])
reached = lambda msg: "result" in (msg or {})  # the server answered; a gateway denial is a JSON-RPC error
served = {t: next((u for u in ("ana", "luis") if t in want[u]), None) for t in others}
ctl = {t: bool(u) and reached(run(t, {}, token=users[u])[2]) for t, u in served.items()}
denied = {t: gw_denied(run(t, {})[2]) for t in others}
s.denial("Marta's calls of every catalog tool outside her roles are denied at the gateway",
         control=bool(others) and all(ctl.values()), blocked=all(denied.values()), why=str(denied),
         control_why=f"a user with the role didn't get a result: {ctl}")
# platform-admin, the lab's try-everything user: a password grant with $PA in the probe.
pa = (jload(ct._sh('curl -sS -m 30 -d grant_type=password -d client_id="$1" -d scope=openid --data-urlencode '
                   'username=platform-admin --data-urlencode "password=$PA" "$KC/realms/contoso/protocol/openid-connect/token"',
                   f"smoke-gw-{ct.tag}"), {}) or {}).get("access_token", "")
people = {t for t, rs in ROLES.items() if not all(r.startswith("agent-") for r in rs)}  # tools some person may call
pa_tools, hr_only = tools(pa)[0] if pa else set(), {"get_salary_bands", "get_team_absences"}
s.denial("platform-admin lists every person's catalog tool, salary bands and team absences included; Marta lists neither",
         control=bool(people) and pa_tools == people, blocked=hr_only <= people and not hr_only & got["marta"],
         why=str(sorted(hr_only & got["marta"])), control_why=f"platform-admin: +{sorted(pa_tools - people)} -{sorted(people - pa_tools)}")
# The unattended agent calls /mcp as itself: client credentials of jira-digest-agent ($JD in the probe).
def agent_token(secret=""):
    out = ct._sh('s="${1:-$JD}"; curl -sS -m 30 -u "jira-digest-agent:$s" -d grant_type=client_credentials '
                 '"$KC/realms/contoso/protocol/openid-connect/token"', secret)
    return (jload(out, {}) or {}).get("access_token", "")


agent = agent_token()
agent_tools = tools(agent)[0] if agent else set()
s.check("the jira-digest agent's own token lists only searchJiraIssuesUsingJql and getJiraIssue",
        agent_tools == {"searchJiraIssuesUsingJql", "getJiraIssue"}, f"token: {bool(agent)}, tools: {sorted(agent_tools)}")
s.denial("the jira-digest agent's getConfluenceContent is denied at the gateway",
         control=reached(run("getConfluenceContent", {}, token=ct.token())[2]),
         blocked=bool(agent) and gw_denied(run("getConfluenceContent", {}, token=agent)[2]),
         control_why="Marta (employee) didn't get a result")
s.denial("a wrong jira-digest agent secret gets no token", control=bool(agent),
         blocked=not agent_token(secrets.token_hex(12)), control_why="the right secret got no token")

# A workflow's own identity (client credentials, role workflow-leave-request) books an absence through /mcp;
# no person's token lists or calls that tool. The client is the smoke's own, deleted afterwards.
def workflow_token():
    name = f"smoke-gw-{ct.tag}-wf"
    mapper = lambda aud, kind: {"name": f"audience {aud}", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
                                "config": {f"included.{kind}.audience": aud, "access.token.claim": "true"}}
    ct.admin("POST", "/contoso/clients", {"clientId": name, "enabled": True, "publicClient": False, "serviceAccountsEnabled": True,
                                          "standardFlowEnabled": False, "directAccessGrantsEnabled": False, "fullScopeAllowed": True,
                                          "protocolMappers": [mapper("lab-gateway", "custom"), mapper("lab-gateway-exchange", "client")]})
    cid = ct._client_id(name)
    try:
        user = (ct.adm("GET", f"/clients/{cid}/service-account-user") or {}).get("id", "")
        role = ct.adm("GET", "/roles/workflow-leave-request")
        ct.admin("POST", f"/contoso/users/{user}/role-mappings/realm", [role])
        secret = (ct.adm("GET", f"/clients/{cid}/client-secret") or {}).get("value", "")
        out = ct._sh('curl -sS -m 30 -u "$1:$2" -d grant_type=client_credentials "$KC/realms/contoso/protocol/openid-connect/token"',
                     name, secret)
        return (jload(out, {}) or {}).get("access_token", "")
    except (KeyError, TypeError):
        return ""


wf_name = f"smoke-gw-{ct.tag}-wf"
booked, booking = False, {"employee": "marta", "start": "2027-01-11", "end": "2027-01-15", "requester": "marta", "approver": "luis"}
s.on_exit(lambda: ct.adm("DELETE", "/clients/" + (ct._client_id(wf_name) or "x")))  # the only holder of the write role
wf = workflow_token()
msg = run("book_absence", booking, token=wf)[2] if wf else None
try:  # the returned row, not any older one: the VM's contoso-hr keeps bookings until it restarts
    made = json.loads(msg["result"]["content"][0]["text"])["id"] if not msg["result"].get("isError") else ""
except (KeyError, TypeError, IndexError, ValueError):
    made = ""
mine = rows(run("get_my_absences", {}, token=ct.token())[2]) or []
booked = s.check("a workflow identity's book_absence through /mcp books Marta's leave, which her get_my_absences then shows",
                 bool(made) and made in {r.get("id") for r in mine}, f"token: {bool(wf)}, {text(msg)[:120]}")
gone = ct._client_id(wf_name)
if gone:
    ct.adm("DELETE", "/clients/" + gone)
luis = ct.mint("luis")
s.denial("book_absence is not listed to Luis or platform-admin and Luis's call is refused at the gateway", control=booked,
         blocked=bool(pa) and "book_absence" not in tools(luis)[0] | pa_tools and gw_denied(run("book_absence", booking, token=luis)[2]),
         why=f"Luis lists it: {'book_absence' in tools(luis)[0]}")

# ---------------------------------------------------------------- audit records (ADR 0036)
# The gateway's access log, one OTLP record per call; e2e prints them with the collector's debug exporter.
SEL = "app.kubernetes.io/name=opentelemetry-collector,app.kubernetes.io/instance=otel-collector"


def records(tid):
    """[(attributes, raw text)] of the audit records of trace tid in the collector's log."""
    out = s.out("-n", O, "logs", "-l", SEL, "--since=30m", "--tail=-1", timeout=60)
    blocks = [b.split("\nFlags:")[0] for b in out.split("LogRecord #")[1:]]
    return [(dict(re.findall(r"^\s+-> ([\w./-]+): \w+\((.*)\)$", b, re.M)), b) for b in blocks if f"Trace ID: {tid}\n" in b]


def traced(tid=None):
    tid = tid or secrets.token_hex(16)
    return tid, ("-H", f"traceparent: 00-{tid}-{secrets.token_hex(8)}-01")


def audited(tool, token, tid=None):
    """The audit records of one tools/call (only the call carries the traceparent)."""
    tid, tp = traced(tid)
    run(tool, {}, token=token, headers=tp)
    return [r for r, _ in wait_until(lambda: records(tid), 30, step=3) or []]


one = lambda recs, **want: len(recs) == 1 and all(recs[0].get(k) == v for k, v in want.items())
marta = audited("get_my_absences", ct.token())
mine_ok = s.check("Marta's allowed contoso-hr call is one allow record with her sub, client and tool",
                  one(marta, decision="allow", sub=claims.get("sub"), agent=claims.get("azp"), tool="get_my_absences",
                      **{"http.response.status_code": "200"}), str(marta)[:300])
a_claims = jwt_claims(ana)
a_ok = next(iter(sorted(want["ana"])), "")
a_no = next(iter(sorted(set(ROLES) - want["ana"])), "createJiraIssue")
a_rec, a_den = audited(a_ok, ana), audited(a_no, ana)
s.denial(f"Ana's {a_no}, refused by the allowlist (a JSON-RPC error on HTTP 200), is one deny record",
         control=one(a_rec, decision="allow", sub=a_claims.get("sub"), tool=a_ok),
         blocked=one(a_den, decision="deny", sub=a_claims.get("sub")) and a_no in (a_den[0].get("tool"), a_den[0].get("gen_ai.tool.name")),
         why=str(a_den)[:300], control_why=f"her allowed {a_ok} left no allow record: {str(a_rec)[:200]}")
tid5, tp = traced()
post(URL, "", call("get_my_absences", {}), token="", headers=tp)
anon = [r for r, _ in wait_until(lambda: records(tid5), 30, step=3) or []]
s.denial("a /mcp call without a token is one deny record with status 401", control=mine_ok,
         blocked=one(anon, decision="deny", **{"http.response.status_code": "401"}), why=str(anon)[:300])
# A model call with a prompt canary, plus the traced tool calls above (argument canary, echoed error).
pcan, tid6 = "CANARY-PROMPT-4713", secrets.token_hex(16)
s.sh(c, 'u="$1"; shift; curl -sS -m 70 -H "content-type: application/json" "$@" --data-binary @- "$u"',
     f"http://lab-gateway.{P}.svc/v1/chat/completions", "-H", f"authorization: Bearer {ct.token()}", *traced(tid6)[1],
     input=json.dumps({"model": "fast", "max_tokens": 16, "messages": [{"role": "user", "content": f"Reply: ok {pcan}"}]}), timeout=90)
model = wait_until(lambda: records(tid6), 30, step=3) or []
read = {t: records(t) for t in [tid6] + ([tid, tid2] if called else [])}
raw = "".join(b for recs in read.values() for _, b in recs).lower()
s.denial("no audit record holds the prompt, the tool arguments, an error message or the user's name or email",
         control=one([r for r, _ in model], decision="allow", **{"agw.ai.original_model": "fast"}) and len(pii) >= 2
         and called and all(len(v) == 1 for v in read.values()),
         blocked=bool(raw) and not [x for x in [pcan, canary, "CANARY-ERR-4712", "auth-ok", *pii] if x.lower() in raw],
         why="found", control_why=f"a traced call left no single record: {[(k[:6], len(v)) for k, v in read.items()]} {str(model)[:160]}")

# Revocation lags by the access token's lifetime: a refresh re-reads the roles.
g = ct.grant("ana")
old, refresh = g.get("access_token", ""), g.get("refresh_token", "")
if not (old and refresh and rows(run("get_salary_bands", {}, token=old)[2])):
    s.skip("role revocation after a token refresh", "control: Ana's token can't call get_salary_bands")
elif not ct.role("remove", "ana", "hr"):
    s.bad("role revocation after a token refresh", "couldn't remove Ana's hr role")
else:
    s.on_exit(lambda: ct.role("add", "ana", "hr"))
    new = ct.renew(refresh)
    nlist = tools(new)[0]
    s.denial("after removing Ana's hr role her refreshed token neither lists nor calls get_salary_bands",
             control=bool(new) and "get_my_absences" in nlist,
             blocked="get_salary_bands" not in nlist and gw_denied(run("get_salary_bands", {}, token=new)[2]),
             why=str(sorted(nlist)), control_why="the refreshed token doesn't list her tools")
    s.check("Ana's token minted before the change still calls get_salary_bands until it expires",
            "get_salary_bands" in tools(old)[0] and rows(run("get_salary_bands", {}, token=old)[2]))
    ct.role("add", "ana", "hr")

# ---------------------------------------------------------------- retries: models only
# A tool call may not be idempotent: the gateway sends it once. Model requests on the same
# listener keep their retry (the control: a 429 is retried and served by the next tier).
def llm_mock(cmd):
    s.k("-n", P, "exec", "deploy/llm-mock", "--", "sh", "-c", cmd)


def fast(tid=None):
    """The reply of alias fast (the llm-mock answers "mock <model>"), optionally traced."""
    tp = ("-H", f"traceparent: 00-{tid}-{secrets.token_hex(8)}-01") if tid else ()
    _, out = s.sh(c, 'u="$1"; shift; curl -sS -m 70 -H "content-type: application/json" "$@" --data-binary @- "$u"',
                  f"http://lab-gateway.{P}.svc/v1/chat/completions", "-H", f"authorization: Bearer {ct.token()}", *tp,
                  input=json.dumps({"model": "fast", "max_tokens": 16, "messages": [{"role": "user", "content": "Reply: ok"}]}),
                  timeout=90)
    try:
        return jload(out, {})["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return ""


def attempts(tid):
    """Upstream statuses under the trace's one model span, else None."""
    try:
        spans = jtrace(tid, '"gen_ai.request.model"')["data"][0]["spans"]
    except (KeyError, IndexError, TypeError):
        return None
    tags = lambda sp: {x["key"]: x["value"] for x in sp.get("tags", [])}
    llm = [sp for sp in spans if "gen_ai.request.model" in tags(sp)]
    return [str(tags(k).get("http.status")) for k in spans if any(r.get("spanID") == llm[0]["spanID"] for r in k.get("references", []))] \
        if len(llm) == 1 else None


tried = None
if wait_until(lambda: fast() == "mock groq-gpt-oss-20b", 90, step=10):  # not evicted by an earlier 429
    s.on_exit(lambda: llm_mock("rm -f /tmp/429-groq-gpt-oss-20b"))
    llm_mock("touch /tmp/429-groq-gpt-oss-20b")
    tid4 = secrets.token_hex(16)
    served = fast(tid4)
    llm_mock("rm -f /tmp/429-groq-gpt-oss-20b")
    tried = (served, attempts(tid4))
before = calls()
st, _, msg = run("searchConfluence", {"cql": "UNAVAILABLE"})
n = calls().get("searchConfluence", 0) - before.get("searchConfluence", 0)
s.denial("a tools/call whose server answers 503 reaches it once and the client gets the error",
         control=bool(tried) and tried[0] == "mock groq-qwen-27b" and tried[1].count("429") == 1
         and tried[1][tried[1].index("429") + 1] == "200",  # the guard webhook's own calls are 200s around it
         blocked=n == 1 and "auth-ok" not in text(msg) and (st >= 400 or "error" in (msg or {})),
         why=f"{n} call(s), {st} {str(msg)[:120]}", control_why=f"a model request on /mcp's listener got no retry after a 429: {tried}")

# contoso-hr at 0 replicas: Rovo still lists and answers (control: its tools are gone).
def scale(n):
    s.k("-n", "tools", "scale", "deployment/contoso-hr", f"--replicas={n}")


s.on_exit(lambda: scale(1))
scale(0)
s.k("-n", "tools", "wait", "pod", "-l", "app=contoso-hr", "--for=delete", "--timeout=60s", timeout=90)
down = tools()[0]
st, _, msg = run("searchJiraIssuesUsingJql", {"jql": "project = ITS"})
s.denial("with contoso-hr down, Rovo still lists and answers", control="get_my_absences" not in down,
         blocked="searchJiraIssuesUsingJql" in down and text(msg) == "mock searchJiraIssuesUsingJql auth-ok",
         why=f"{sorted(down)} / {text(msg)[:80]}", control_why="contoso-hr's tools are still listed")
scale(1)
s.k("-n", "tools", "rollout", "status", "deployment/contoso-hr", "--timeout=120s", timeout=150)

# ---------------------------------------------------------------- site binding (ADR 0020)
site_chk = lambda *a: subprocess.run([os.path.join(HERE, "check-site.sh"), *a], capture_output=True, text=True,
                                     env={**os.environ, "KUBE_CONTEXT": s.ctx})
ok_site, no_site = site_chk(F), site_chk("tools")
s.denial("check-site.sh fails clearly without the ConfigMap and rejects a non-UUID or the nil UUID", control=ok_site.returncode == 0,
         blocked=no_site.returncode != 0 and "lab-settings" in no_site.stderr + no_site.stdout
         and site_chk("--value", "other-site").returncode and site_chk("--value", "00000000-0000-0000-0000-000000000000").returncode,
         why=(no_site.stderr + no_site.stdout)[-160:], control_why="the owner's site isn't accepted: " + ok_site.stderr[-120:])
site = s.out("-n", F, "get", "configmap", "lab-settings", "-o", "jsonpath={.data.cloudId}")
tag = secrets.token_hex(4)
sid, _ = session()
post(URL, sid, call("getJiraIssue", {"issueIdOrKey": f"CID-{tag}-none"}))
post(URL, sid, call("getJiraIssue", {"cloudId": "other-site", "issueIdOrKey": f"CID-{tag}-other"}))
seen = jload(s.curl(direct, MOCK + "/cloudids", timeout=5)[1], {}) or {}
got = (seen.get(f"CID-{tag}-none"), seen.get(f"CID-{tag}-other"))
s.denial("calls without cloudId and with another site both reach the stand-in with the configured site",
         control=None not in got, blocked=got == (site, site), why=str(got), control_why="the stand-in didn't record the calls")
schemas = (tools()[1] or {}).get("result", {}).get("tools", [])
has_cid = [t["name"] for t in schemas
           if "cloudId" in (t.get("inputSchema", {}).get("properties") or {}) or "cloudId" in (t.get("inputSchema", {}).get("required") or [])]
s.check("tools/list hides the cloudId parameter (models never fill it in)", bool(listed) and not has_cid, str(has_cid))


def nosite():
    """A throwaway copy of rovo-mcp in tools (no lab-settings there): (Ready, message, inventory)."""
    o = s.get("-n", F, "kustomization", "rovo-mcp")
    spec = o.get("spec", {})
    spec.pop("dependsOn", None)
    spec["sourceRef"]["namespace"], spec["targetNamespace"], spec["prune"] = F, "tools", False
    s.k("apply", "-f", "-", input=json.dumps({"apiVersion": o["apiVersion"], "kind": o["kind"],
                                               "metadata": {"name": "smoke-rovo-nosite", "namespace": "tools"}, "spec": spec}))
    cond = {}
    for _ in range(60):
        st = s.get("-n", "tools", "kustomization", "smoke-rovo-nosite").get("status", {})
        cond = next((x for x in st.get("conditions", []) if x["type"] == "Ready"), {})
        if cond.get("status") == "False":
            break
        time.sleep(2)
    s.k("-n", "tools", "delete", "kustomization", "smoke-rovo-nosite", "--ignore-not-found", "--timeout=60s")
    return cond.get("status"), cond.get("message", ""), (st.get("inventory") or {}).get("entries")


s.on_exit(lambda: s.k("-n", "tools", "delete", "kustomization", "smoke-rovo-nosite", "configmap/lab-settings",
                      "--ignore-not-found", "--timeout=60s"))
ready = any(x["type"] == "Ready" and x["status"] == "True" for x in s.get("-n", F, "kustomization", "rovo-mcp").get("status", {}).get("conditions", []))
got = nosite() if ready else None
s.denial("without ConfigMap lab-settings the Kustomization is not Ready, applies nothing and names it", control=ready,
         blocked=got and got[0] == "False" and "lab-settings" in got[1] and not got[2], why=str(got)[:200],
         control_why="rovo-mcp itself isn't Ready")
s.k("-n", "tools", "create", "configmap", "lab-settings", "--from-literal=otherKey=x")
got = nosite() if ready else None
s.k("-n", "tools", "delete", "configmap", "lab-settings", "--ignore-not-found")
s.denial("with lab-settings lacking key cloudId the Kustomization is not Ready, applies nothing and names it", control=ready,
         blocked=got and got[0] == "False" and "cloudId" in got[1] and not got[2], why=str(got)[:200],
         control_why="rovo-mcp itself isn't Ready")

# ---------------------------------------------------------------- web_search
tid3 = secrets.token_hex(16)
st, _, msg = run("web_search", {"query": "kubernetes release"}, headers=("-H", f"traceparent: 00-{tid3}-{secrets.token_hex(8)}-01"))
urls = [r.get("url") for r in (jload(text(msg), {}) or {}).get("results", [])]
ws = s.check("Marta's web_search through /mcp returns the stand-in's result URLs", urls[:1] == ["https://news.example.org/fake-1"],
             f"{st} {urls}")
if ws:
    # The gateway's span may land a batch after the server's.
    who = wait_until(lambda: [x.get("enduser.pseudo.id") for x in tool_spans(jtrace(tid3, '"enduser.pseudo.id"'))
                              if x.get("gen_ai.tool.name") == "web_search" and x.get("enduser.pseudo.id")], 15, step=3)
    s.check("the web_search span carries Marta's pseudonymous id", who and who[0] == claims.get("sub"), str(who))
code, _ = s.curl(c, URL, "-o", "/dev/null", "-H", "content-type: application/json", "-H", "accept: application/json, text/event-stream",
                 "-d", call("web_search", {"query": "kubernetes release"}), timeout=10)
s.denial("web_search through /mcp without a token gets 401", control=ws, blocked=code == 401, why=str(code))

# contoso-hr rejects Marta's gateway token sent directly (it admits only the proxy's label), so
# the /mcp call above carried an exchanged one. Last: no /mcp call follows this probe.
if not hr_ok:
    s.skip("contoso-hr rejects the user's gateway token", "control: the /mcp call failed")
else:
    like = s.probe(P, "smoke-mcp-proxylike", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
    s.ready(like)
    code, _ = s.curl(like, HR_URL, "-o", "/dev/null", "-H", f"authorization: Bearer {ct.token()}", "-H", "content-type: application/json",
                     "-H", "accept: application/json, text/event-stream", "-d", call("get_my_absences", {}), timeout=10)
    s.k("-n", P, "delete", "pod", "smoke-mcp-proxylike", "--ignore-not-found", "--timeout=60s")
    s.check("contoso-hr rejects Marta's un-exchanged gateway token (401), so /mcp sent an exchanged one", code == 401, str(code))
s.flux_ready()
s.done()
