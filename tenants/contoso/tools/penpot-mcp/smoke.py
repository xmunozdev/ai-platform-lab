#!/usr/bin/env python3
"""penpot-mcp, called straight from probes: the lab-gateway proxy's label reaches it and gets the stand-in's file
(the server read it with the Secret's token); a pod in agents with its own egress to it, but not the gateway's
label, can't connect. The call through /mcp as contoso-coder, and the callers that get no Penpot tool: platform/agent-runtime/hosted-agents."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "scripts", "lib"))
from smoke import Smoke

URL = "http://penpot-mcp.tools.svc.cluster.local:8080/mcp"
s = Smoke("tenants/contoso/tools/penpot-mcp")
gw = s.probe("platform", "smoke-pp-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
out = s.probe("agents", "smoke-pp-out", {"smoke-role": "penpot-mcp-egress-control"}, image=s.CURL)
s.ready(gw, out)

body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_designs", "arguments": {}}})
call = lambda pod: s.curl(pod, URL, "-X", "POST", "-H", "content-type: application/json",
                          "-H", "accept: application/json, text/event-stream", "-d", body, timeout=30)
code, text = call(gw)
try:
    d = json.loads(json.loads(text)["result"]["content"][0]["text"])
    names = [x["name"] for x in d["designs"]]
except (KeyError, IndexError, TypeError, ValueError):
    d, names = {}, [text[:200]]
good = s.check("list_designs returns the stand-in's 'Leave request' file labelled untrusted design content",
               code == 200 and names == ["Leave request"] and d.get("source") == "untrusted design content", f"{code} {names}")
s.denial("only the proxy in platform connects to penpot-mcp (not a pod in agents whose egress allows it)",
         control=good, blocked=call(out)[0] == 0, control_why="the call through the proxy's label failed")
s.done()
