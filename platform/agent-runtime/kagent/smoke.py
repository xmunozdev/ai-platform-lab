#!/usr/bin/env python3
"""kagent in agents: the test Agent (e2e/agent.yaml) answers an A2A message through the
controller from an agents A2A client, with its model call going through lab-gateway and traced
in the collector (the Jaeger stand-in); a pod in another namespace, whose own egress allows it,
can reach neither the controller's API nor the agent's A2A port; an unlabelled agents pod can't
reach the controller either."""
import datetime, os, sys, time, uuid
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke, jload, wait_until

A = "agents"
CTRL = f"kagent-controller.{A}.svc.cluster.local"
s = Smoke("platform/agent-runtime/kagent")

client = s.probe(A, "smoke-a2a-client", {"lab.ai/a2a-client": "true"}, image=s.CURL)
# Unlabelled, but its own egress allows the controller (e2e/): only the controller's ingress stops it.
unlabelled = s.probe(A, "smoke-a2a-unlabelled", {"smoke-role": "kagent-unlabelled"})
outsider = s.probe("tools", "smoke-kagent-outsider", {"smoke-role": "kagent-outsider"}, image=s.CURL)
s.ready(client, unlabelled, outsider)
# The controller creates the agent's Deployment; its image is pulled on first use.
up = s.k("-n", A, "rollout", "status", "deployment/smoke-echo", "--timeout=300s", timeout=330)[0] == 0
agent_ip = s.out("-n", A, "get", "pods", "-l", "kagent=smoke-echo", "--field-selector=status.phase=Running",
                 "-o", "jsonpath={.items[0].status.podIP}")

since = time.time()
msg = ('{"jsonrpc":"2.0","id":"1","method":"message/send","params":{"message":{"role":"user","kind":"message",'
       f'"messageId":"{uuid.uuid4()}","parts":[{{"kind":"text","text":"Say hello."}}]}}}}}}')
code, body = s.curl(client, f"http://{CTRL}:8083/api/a2a/{A}/smoke-echo/", "-H", "Content-Type: application/json",
                    "-d", msg, timeout=90)
answered = up and code == 200 and "mock " in body
s.check("an agents A2A client gets the test agent's model answer over A2A", answered,
        f"agent up: {up}; {code} {body[-200:]}")


def gateway_span():
    """A lab-gateway span whose client is the agent pod, since the A2A call (Jaeger v3 API)."""
    iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = jload(s.raw("/api/v1/namespaces/observability/services/http:jaeger:16686/proxy/api/v3/traces"
                    f"?query.service_name=lab-gateway&query.start_time_min={iso(since - 60)}"
                    f"&query.start_time_max={iso(time.time() + 60)}&query.search_depth=100"), {}) or {}
    for r in (d.get("result") or {}).get("resourceSpans", []):
        for ss in r.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                a = {x["key"]: list(x["value"].values())[0] for x in sp.get("attributes", [])}
                if a.get("client.address") == agent_ip and a.get("agw.ai.original_model") == "fast":
                    return True
    return False


s.check("the agent's model call is a lab-gateway trace in the collector", bool(agent_ip) and wait_until(gateway_span, 60),
        "no span from the agent pod")

for what, host, port in (("the controller's API", CTRL, 8083), ("the agent's A2A port", f"smoke-echo.{A}.svc", 8080)):
    s.denial(f"a tools pod whose egress allows it can't reach {what}", control=answered,
             blocked=not s.tcp(outsider, host, port), control_why="the agents A2A client got no answer")
s.denial("an unlabelled agents pod whose egress allows it can't reach the controller's API", control=answered,
         blocked=not s.tcp(unlabelled, CTRL, 8083), control_why="the agents A2A client got no answer")
s.flux_ready()
s.done()
