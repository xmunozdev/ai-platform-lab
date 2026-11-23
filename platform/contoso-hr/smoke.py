#!/usr/bin/env python3
"""contoso-hr (ADR 0025), called straight from a probe with the gateway proxy's label: with
tokens from Keycloak's real exchange (lab-gateway-exchange -> aud contoso-hr) Marta sees only
her absences, Luis only his reports' and Ana every team's; a gateway-audience token gets 401;
the proxy's label outside platform can't connect. Expired and foreign-signed tokens:
app/test_server.py (runs at image build)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, secret_env

URL = "http://contoso-hr.tools.svc.cluster.local:8080/mcp"
s = Smoke("platform/contoso-hr")
gw = s.probe("platform", "smoke-hr-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
out = s.probe("agents", "smoke-hr-out", {"gateway.networking.k8s.io/gateway-name": "lab-gateway",
                                         "smoke-role": "contoso-hr-egress-control"}, image=s.CURL)  # e2e/: may send to contoso-hr
s.ready(gw, out)
ct = Contoso(s, "hr")
if not ct.start(extra_env=[secret_env("GX", "keycloak-gateway-exchange", "client-secret")]):
    s.bad("tokens of Marta, Luis and Ana", "couldn't create the smoke's copy of lab-cli")


def call(token, tool):
    """(status, sorted employees of the rows, or the error)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {}}})
    code, text = s.curl(gw, URL, "-X", "POST", "-H", f"Authorization: Bearer {token}", "-H", "content-type: application/json",
                        "-H", "accept: application/json, text/event-stream", "-d", body, timeout=10)
    d = jload(text, {}) or {}
    try:
        return code, ",".join(sorted({r["employee"] for r in d["result"]["structuredContent"]["result"]}))
    except (KeyError, TypeError):
        return code, d.get("error") if isinstance(d, dict) else text[:80]


gwtok = {u: ct.mint(u) for u in ("marta", "luis", "ana")}
hrtok = {u: ct.exchange(t)[1].get("access_token", "none") for u, t in gwtok.items()}
mine = call(hrtok["marta"], "get_my_absences")
s.check("Marta's contoso-hr token: get_my_absences returns only her rows", mine == (200, "marta"), str(mine))
team = (call(hrtok["luis"], "get_team_absences"), call(hrtok["ana"], "get_team_absences"))
s.check("get_team_absences: Luis gets his reports only, Ana (hr) every team",
        team == ((200, "jordi,marta"), (200, "ana,carmen,elena,jordi,luis,marta,pablo")), str(team))
s.denial("Marta's gateway token (aud lab-gateway, not exchanged) gets 401", control=mine == (200, "marta"),
         blocked=call(gwtok["marta"], "get_my_absences") == (401, "invalid_token"))
s.denial("a probe with the proxy's label outside platform can't connect", control=mine == (200, "marta"),
         blocked=s.curl(out, URL, "-o", "/dev/null", timeout=5)[0] == 0)
s.done()
