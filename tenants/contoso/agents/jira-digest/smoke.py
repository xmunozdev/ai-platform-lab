#!/usr/bin/env python3
"""The jira-digest agent in agents: asked over A2A for a digest of open issues, it calls Rovo (the
stand-in, serving tenants/contoso/systems/fake-contoso) through its token proxy and answers with their keys; the
gateway's spans of its model and tool calls carry the agent's own service-account sub. Asked to
read Confluence, no Confluence call reaches Rovo, while an employee's does; a run that keeps
calling tools stops at 8. An agent identity past its daily token budget or its /mcp request rate
gets 429 while Marta doesn't; through the proxy, Confluence is denied at the gateway (the agent's
identity has two Jira tools only), while a Jira tool passes; an agents pod that isn't the agent
can't reach the proxy."""
import datetime, json, os, re, sys, time, uuid
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, jwt_claims, secret_env, wait_until

A, P = "agents", "platform"
HERE = os.path.dirname(os.path.abspath(__file__))
A2A = f"http://kagent-controller.{A}.svc.cluster.local:8083/api/a2a/{A}/jira-digest/"
PROXY_HOST = f"jira-digest-token-proxy.{A}.svc.cluster.local"
PROXY, MCP = f"http://{PROXY_HOST}:8080/mcp", f"http://lab-gateway.{P}.svc/mcp"
MOCK = f"http://mcp-mock.{P}.svc:8080"
CONFLUENCE = ("getConfluenceContent", "searchConfluence")
ISSUES = json.load(open(os.path.join(HERE, "..", "..", "systems", "fake-contoso", "jira.json")))
OPEN = {i["key"] for i in ISSUES if i["key"].startswith("ITS-") and i["status"] != "Done"}
BUDGET_USER = "smoke-budget-jira-digest"  # an agent identity's client
s = Smoke("tenants/contoso/agents/jira-digest")

client = s.probe(A, "smoke-jd-a2a", {"lab.ai/a2a-client": "true"}, image=s.CURL)
# Its own egress allows the proxy (e2e/): only the proxy's ingress stops it.
outsider = s.probe(A, "smoke-jd-outsider", {"smoke-role": "jira-digest-outsider"}, image=s.CURL)
direct = s.probe(P, "smoke-jd-direct", {"smoke-role": "mcp-direct"}, image=s.CURL)  # reads the stand-in's counters
gw = s.probe(P, "smoke-jd-gw", {"lab.ai/gateway-client": "true"}, image=s.CURL)
s.ready(client, outsider, direct, gw)
ct = Contoso(s, "jira-digest")
if not ct.start([secret_env("JD", "jira-digest-agent-client", "client-secret")]):
    s.bad("smoke clients for Marta's tokens in realm contoso", "couldn't create them")
out = ct._sh('curl -sS -m 30 -u "jira-digest-agent:$JD" -d grant_type=client_credentials '
             '"$KC/realms/contoso/protocol/openid-connect/token"')
agent = jwt_claims((jload(out, {}) or {}).get("access_token", ""))
up = s.k("-n", A, "rollout", "status", "deployment/jira-digest", "--timeout=300s", timeout=330)[0] == 0


def a2a(text):
    """(status, body) of an A2A message/send to the agent."""
    msg = json.dumps({"jsonrpc": "2.0", "id": "1", "method": "message/send", "params": {"message": {
        "role": "user", "kind": "message", "messageId": str(uuid.uuid4()), "parts": [{"kind": "text", "text": text}]}}})
    return s.curl(client, A2A, "-H", "Content-Type: application/json", "-d", msg, timeout=120)


def mcp(pod, url, tool, args, token=""):
    """The JSON-RPC answer of tools/call after initialize (JSON or the last SSE data:), or None."""
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "lab-smoke", "version": "0"}}})
    call = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    _, raw = s.sh(pod, 'u="$1"; T="$2"; c() { if [ -n "$T" ]; then curl -sS -m 30 -H "authorization: Bearer $T" "$@"; '
                       'else curl -sS -m 30 "$@"; fi; }; '
                       'h="accept: application/json, text/event-stream"; j="content-type: application/json"; '
                       'sid="$(c -D - -o /dev/null -H "$h" -H "$j" -d "$3" "$u" | tr -d "\\r" | '
                       'sed -n "s/^[Mm]cp-[Ss]ession-[Ii]d: *//p")"; '
                       'c -o /dev/null -H "$h" -H "$j" -H "mcp-session-id: $sid" '
                       '-d \'{"jsonrpc":"2.0","method":"notifications/initialized"}\' "$u"; '
                       'c -H "$h" -H "$j" -H "mcp-session-id: $sid" -d "$4" "$u"',
                  url, token, init, call, timeout=120)
    data = [l[5:].strip() for l in raw.split("\n") if l.startswith("data:")]
    return jload(data[-1] if data else raw.strip())


calls = lambda: jload(s.curl(direct, MOCK + "/calls", timeout=5)[1], {}) or {}
reached = lambda msg: "result" in (msg or {})
gw_denied = lambda msg: not reached(msg) and "unknown resource" in json.dumps(msg or {})

# ---------------------------------------------------------------- the digest, as the agent
since = time.time()
code, body = a2a("Summarise open issues in project ITS: use searchJiraIssuesUsingJql with project = ITS AND status != Done.")
keys = set(re.findall(r"ITS-\d+", body))
digest = s.check("an A2A digest of open ITS issues names exactly the open fake-Contoso issue keys",
                 up and code == 200 and "digest:" in body and bool(OPEN) and keys == OPEN,
                 f"agent up: {up}; {code}; missing {sorted(OPEN - keys)[:5]}, extra {sorted(keys - OPEN)[:5]}; {body[-160:]}")


def span_ids():
    """enduser.pseudo.id of lab-gateway's model (alias fast) and searchJiraIssuesUsingJql spans since
    the digest (Jaeger v3 API): {"model": [...], "tool": [...]}."""
    iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = jload(s.raw("/api/v1/namespaces/observability/services/http:jaeger:16686/proxy/api/v3/traces"
                    f"?query.service_name=lab-gateway&query.start_time_min={iso(since - 5)}"
                    f"&query.start_time_max={iso(time.time() + 60)}&query.search_depth=100"), {}) or {}
    ids = {"model": [], "tool": []}
    for r in (d.get("result") or {}).get("resourceSpans", []):
        for ss in r.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                a = {x["key"]: list(x["value"].values())[0] for x in sp.get("attributes", [])}
                kind = ("tool" if a.get("gen_ai.tool.name") == "searchJiraIssuesUsingJql"
                        else "model" if a.get("agw.ai.original_model") == "fast" else None)
                if kind and a.get("enduser.pseudo.id"):
                    ids[kind].append(a["enduser.pseudo.id"])
    return ids if ids["model"] and ids["tool"] else None


ids = (wait_until(span_ids, 60, step=5) or span_ids() or {}) if digest else {}
s.check("the digest's gateway model and tool spans carry the agent's service-account sub, not a user's",
        bool(agent.get("sub")) and agent.get("preferred_username") == "service-account-jira-digest-agent"
        and bool(ids) and set(ids["model"] + ids["tool"]) == {agent["sub"]},
        f"span ids {ids}; agent {agent.get('preferred_username')}")

# ---------------------------------------------------------------- Confluence: denied
before = calls()
code, body = a2a("Read the Confluence page 'VPN runbook': use getConfluenceContent.")
after = calls()
marta = mcp(gw, MCP, "getConfluenceContent", {"pageId": "1"}, ct.token())
s.denial("asked to read Confluence, the agent (not offered the tool) answers and no Confluence call reaches Rovo",
         control=reached(marta) and calls().get("getConfluenceContent", 0) > after.get("getConfluenceContent", 0),
         blocked=code == 200 and "mock " in body and "digest:" not in body
         and all(after.get(t, 0) == before.get(t, 0) for t in CONFLUENCE),
         why=f"{code} {body[-120:]}; calls {[after.get(t, 0) - before.get(t, 0) for t in CONFLUENCE]}",
         control_why="Marta (employee) didn't get getConfluenceContent through /mcp")

# ---------------------------------------------------------------- run cap and budgets
before = calls()
# The mock asks for two calls a turn unless the request turns parallel tool calls off.
code, body = a2a("Open ITS-1: use getJiraIssue again and again in parallel.")
n = calls().get("getJiraIssue", 0) - before.get("getJiraIssue", 0)
s.check("a run that keeps calling tools, two at a time if allowed, stops at exactly 8 and says so",
        code == 200 and "limit of 8 tool calls" in body and n == 8, f"{n} calls; {code} {body[-160:]}")


def budget_agent():
    """A throwaway agent identity (role agent-jira-digest, its own sub and buckets, so the real
    agent's budget stays untouched): its access token, or ""."""
    cid_name, sec = BUDGET_USER, uuid.uuid4().hex
    drop = lambda: [ct.adm("DELETE", f"/clients/{c['id']}") for c in ct.adm("GET", f"/clients?clientId={cid_name}") or []]
    s.on_exit(drop)
    drop()
    ct.adm("POST", "/clients", {"clientId": cid_name, "publicClient": False, "secret": sec, "serviceAccountsEnabled": True,
                                "standardFlowEnabled": False, "directAccessGrantsEnabled": False, "protocolMappers": [
                                    {"name": "audience lab-gateway", "protocol": "openid-connect",
                                     "protocolMapper": "oidc-audience-mapper",
                                     "config": {"included.custom.audience": "lab-gateway", "access.token.claim": "true"}}]})
    cid = (ct.adm("GET", f"/clients?clientId={cid_name}") or [{}])[0].get("id")
    user = (ct.adm("GET", f"/clients/{cid}/service-account-user") or {}).get("id") if cid else None
    role = ct.adm("GET", "/roles/agent-jira-digest")
    if not (user and role):
        return ""
    ct.adm("POST", f"/users/{user}/role-mappings/realm", [role])
    out = ct._sh('curl -sS -m 30 -u "$1:$2" -d grant_type=client_credentials "$KC/realms/contoso/protocol/openid-connect/token"',
                 cid_name, sec)
    return (jload(out, {}) or {}).get("access_token", "")


def statuses(token, path, body, n):
    """Statuses of n POSTs of body to lab-gateway's path with the token, in order; 429 for the gateway
    limiter's refusal ("rate limit exceeded": HTTP 429 on models, HTTP 200 with that JSON-RPC error
    on /mcp in v1.8.1), 0 for a 429 that isn't the limiter's."""
    _, out = s.sh(gw, 'i=0; while [ $i -lt "$4" ]; do c="$(curl -sS -m 30 -o /tmp/b -w "%{http_code}" '
                      '-H "authorization: Bearer $1" -H "content-type: application/json" '
                      '-H "accept: application/json, text/event-stream" -d "$3" "$2")"; '
                      'echo "$c $(grep -c "rate limit exceeded" /tmp/b)"; i=$((i+1)); done',
                  token, f"http://lab-gateway.{P}.svc{path}", body, str(n), timeout=600)
    pairs = [l.split() for l in out.splitlines() if len(l.split()) == 2 and l.split()[0].isdigit()]
    return [429 if g != "0" else 0 if c == "429" else int(c) for c, g in pairs]


bot = budget_agent()
CHAT = json.dumps({"model": "fast", "max_tokens": 16, "messages": [{"role": "user", "content": "Reply: ok"}]})
INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                   "capabilities": {}, "clientInfo": {"name": "lab-smoke", "version": "0"}}})
# e2e budget: 300 tokens a day (flux/e2e of platform/ai-gateway/agentgateway); the mock reports 5 per call.
spent = statuses(bot, "/v1/chat/completions", CHAT, 80) if bot else []
after_marta = statuses(ct.token(), "/v1/chat/completions", CHAT, 2)
s.denial("an agent identity past its daily token budget gets 429 on models",
         control=spent[:1] == [200] and after_marta == [200, 200], blocked=429 in spent,
         why=f"{len(spent)} calls, statuses {sorted(set(spent))}",
         control_why=f"the agent's first call {spent[:1]} or Marta's after it {after_marta} wasn't 200")
burst, marta_burst = (statuses(bot, "/mcp", INIT, 70) if bot else []), statuses(ct.token(), "/mcp", INIT, 70)
s.denial("an agent identity past 60 /mcp requests a minute gets the gateway's rate-limit error",
         control=burst[:1] == [200] and marta_burst.count(200) == 70, blocked=429 in burst,
         why=f"statuses {sorted(set(burst))}", control_why=f"the agent's first or Marta's 70 /mcp requests failed: "
                                                         f"{burst[:1]} {sorted(set(marta_burst))}")

# A pod in the agent pod's place (its labels), last: it joins the agent's selectors while it runs.
like = s.probe(A, "smoke-jd-agentlike", {"app": "kagent", "kagent": "jira-digest"}, image=s.CURL)
s.ready(like)
jira = mcp(like, PROXY, "getJiraIssue", {"issueIdOrKey": "ITS-1"})
before = calls()
conf = mcp(like, PROXY, "getConfluenceContent", {"pageId": "1"})
after = calls()
s.denial("the token proxy sends only the agent's token: getConfluenceContent through it is denied at the gateway",
         control=reached(jira), blocked=gw_denied(conf) and after.get("getConfluenceContent", 0) == before.get("getConfluenceContent", 0),
         why=json.dumps(conf)[:160], control_why=f"getJiraIssue through the proxy failed: {json.dumps(jira)[:120]}")
s.denial("an agents pod whose egress allows it can't reach the token proxy", control=reached(jira),
         blocked=not s.tcp(outsider, PROXY_HOST, 8080), control_why="the agent-like pod got no answer through the proxy")
s.k("-n", A, "delete", "pod", "smoke-jd-agentlike", "--ignore-not-found", "--timeout=60s")
s.flux_ready()
s.done()
