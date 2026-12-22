#!/usr/bin/env python3
"""contoso-hr (ADR 0025), called straight from a probe with the gateway proxy's label: with
tokens from Keycloak's real exchange (lab-gateway-exchange -> aud contoso-hr) Marta sees only
her absences, Luis only his reports' and Ana every team's; a gateway-audience token gets 401;
the proxy's label outside platform can't connect; book_absence books for Luis's report and refuses another manager's. Expired and foreign-signed tokens:
app/test_server.py (runs at image build)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, secret_env

URL = "http://contoso-hr.tools.svc.cluster.local:8080/mcp"
s = Smoke("tenants/contoso/systems/contoso-hr")
gw = s.probe("platform", "smoke-hr-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
out = s.probe("agents", "smoke-hr-out", {"gateway.networking.k8s.io/gateway-name": "lab-gateway",
                                         "smoke-role": "contoso-hr-egress-control"}, image=s.CURL)  # e2e/: may send to contoso-hr
s.ready(gw, out)
ct = Contoso(s, "hr")
if not ct.start(extra_env=[secret_env("GX", "keycloak-gateway-exchange", "client-secret")]):
    s.bad("tokens of Marta, Luis and Ana", "couldn't create the smoke's copy of lab-cli")


def call(token, tool, args=None):
    """(status, sorted employees of the rows, or the error)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}})
    code, text = s.curl(gw, URL, "-X", "POST", "-H", f"Authorization: Bearer {token}", "-H", "content-type: application/json",
                        "-H", "accept: application/json, text/event-stream", "-d", body, timeout=10)
    d = jload(text, {}) or {}
    try:
        return code, ",".join(sorted({r["employee"] for r in d["result"]["structuredContent"]["result"]}))
    except (KeyError, TypeError):
        try:  # one row (book_absence), or the tool's refusal
            r = d["result"]
            return code, ("refused: " + r["content"][0]["text"]) if r.get("isError") else json.loads(r["content"][0]["text"])["employee"]
        except (KeyError, TypeError, IndexError, ValueError):
            return code, d.get("error") if isinstance(d, dict) else text[:80]


gwtok = {u: ct.mint(u) for u in ("marta", "luis", "ana")}
hrtok = {u: ct.exchange(t)[1].get("access_token", "none") for u, t in gwtok.items()}
mine = call(hrtok["marta"], "get_my_absences")
s.check("Marta's contoso-hr token: get_my_absences returns only her rows", mine == (200, "marta"), str(mine))
team = (call(hrtok["luis"], "get_team_absences"), call(hrtok["ana"], "get_team_absences"))
s.check("get_team_absences: Luis gets his reports only, Ana (hr) every team",
        team == ((200, "jordi,marta"), (200, "ana,carmen,elena,jordi,luis,marta,pablo")), str(team))
direct = call(hrtok["marta"], "get_team_absences")
s.denial("Marta's direct get_team_absences call is refused by contoso-hr itself (no reports, not hr), Luis as control",
         control=team[0] == (200, "jordi,marta"), blocked=direct[0] == 200 and str(direct[1]).startswith("refused:"), why=str(direct))
# book_absence books as its caller, the run's approver: hr, or the employee's own manager (same dates again: the same row).
leave = lambda who: {"employee": who, "start": "2027-04-05", "end": "2027-04-09", "requester": who, "approver": "luis"}
own_report, other = call(hrtok["luis"], "book_absence", leave("jordi")), call(hrtok["luis"], "book_absence", leave("pablo"))
s.denial("Luis books leave for his report jordi, but contoso-hr refuses his booking for pablo (another manager's)",
         control=own_report == (200, "jordi"), blocked=other[0] == 200 and str(other[1]).startswith("refused:"),
         why=str(other), control_why=f"his report's booking: {own_report}")
s.denial("Marta's gateway token (aud lab-gateway, not exchanged) gets 401", control=mine == (200, "marta"),
         blocked=call(gwtok["marta"], "get_my_absences") == (401, "invalid_token"))
s.denial("a probe with the proxy's label outside platform can't connect", control=mine == (200, "marta"),
         blocked=s.curl(out, URL, "-o", "/dev/null", timeout=5)[0] == 0)
s.done()
