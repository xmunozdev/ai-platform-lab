#!/usr/bin/env python3
"""The hosted contoso-assistant (ADR 0032), called from a probe with the lab-gateway proxy's label:
with Marta's aud contoso-assistant token (Keycloak's exchange by lab-gateway-exchange, as the
gateway will do) "my absences" is answered from her HR rows only, so the agent exchanged her token
and called model coder and /mcp (contoso-hr's exchange) as her; no token or her plain lab-gateway
token, or hers with an altered signature, gets 401; a model that keeps calling tools is stopped after 8; an agents pod can't connect.
Through lab-gateway (model contoso-assistant on listener http): listed in /v1/models; Marta's and Ana's
lab-gateway tokens get each their own rows (the agent refuses lab-gateway tokens, so the proxy exchanged
them for aud contoso-assistant); no token gets 401. Ana, not Luis: the agentgateway smoke spends Luis's budget.
The model is the e2e mock behind coder: it calls the tool named in the question and echoes the
tool's result. Caller prompts and tools, and the cap's count: manifests/test_agent.py."""
import json, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, secret_env

URL = "http://contoso-assistant.agents.svc.cluster.local:8080/v1/chat/completions"
GW = "http://lab-gateway.platform.svc.cluster.local/v1"
s = Smoke("platform/contoso-assistant")
gw = s.probe("platform", "smoke-ca-gw", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"}, image=s.CURL)
# Its own egress allows the agent (e2e/): only the agent's ingress stops it.
outsider = s.probe("agents", "smoke-ca-outsider", {"smoke-role": "contoso-assistant-outsider"}, image=s.CURL)
client = s.probe("platform", "smoke-ca-client", {"lab.ai/gateway-client": "true"}, image=s.CURL)
s.ready(gw, outsider, client)
ct = Contoso(s, "ca")
if not ct.start(extra_env=[secret_env("GX", "keycloak-gateway-exchange", "client-secret")]):
    s.bad("Marta's tokens", "couldn't create the smoke's copy of lab-cli")


def ask(token, question, timeout=90, pod=gw, url=URL):
    """(status, answer text or error) of one chat completion: the agent's Service from the gateway's
    label by default, or lab-gateway's listener http from a gateway client (pod=client, url=GW)."""
    auth = ["-H", f"Authorization: Bearer {token}"] if token else []
    body = json.dumps({"model": "contoso-assistant", "messages": [{"role": "user", "content": question}]})
    code, text = s.curl(pod, url, "-X", "POST", *auth, "-H", "content-type: application/json", "-d", body, timeout=timeout)
    d = jload(text, {}) or {}
    try:
        return code, d["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return code, text[:160]


rows = lambda text: " ".join(sorted(set(re.findall(r"ABS-\d+", str(text))), key=lambda x: int(x[4:]))) or "none"
gwtok = ct.mint("marta")
st, d = ct.exchange(gwtok, audience="contoso-assistant")
catok = d.get("access_token", "")
code, answer = ask(catok, "What are my absences?")
mine = s.check("Marta's contoso-assistant token: 'my absences' is answered from her rows only (ABS-1..3)",
               code == 200 and rows(answer) == "ABS-1 ABS-2 ABS-3", f"exchange {st}, HTTP {code}, rows {rows(answer)}: {str(answer)[-160:]}")
denied = (ask("", "What are my absences?")[0], ask(gwtok, "What are my absences?")[0])
s.denial("no token, or Marta's plain lab-gateway token (not issued for contoso-assistant), gets 401",
         control=mine, blocked=denied == (401, 401), why=str(denied))
# Payload intact (aud contoso-assistant), signature altered: only Keycloak's validation refuses it.
h, p_, sig = (catok.split(".") + ["", "", ""])[:3]
forged = f"{h}.{p_}.{('A' if sig[:1] != 'A' else 'B') + sig[1:]}"
s.denial("Marta's contoso-assistant token with an altered signature gets 401 (Keycloak refuses the exchange)",
         control=mine, blocked=ask(forged, "What are my absences?")[0] == 401)
code, answer = ask(catok, "Call get_my_absences again and again.", timeout=180)
s.check("a model that keeps calling tools is stopped after 8 tool calls with a short answer",
        code == 200 and answer == "Stopped: this run reached its limit of 8 tool calls.", f"HTTP {code}: {str(answer)[:160]}")

# ---------------------------------------------------------------- through lab-gateway
code, d = s.curl(client, GW + "/models", "-H", f"Authorization: Bearer {ct.mint('marta')}")
ids = sorted(m.get("id", "") for m in (jload(d, {}) or {}).get("data", []))
s.check("lab-gateway's /v1/models lists contoso-assistant", code == 200 and "contoso-assistant" in ids, f"HTTP {code}: {ids}")
via = lambda user: ask(ct.mint(user), "What are my absences?", pod=client, url=GW + "/chat/completions")
code, answer = via("marta")
marta_gw = s.check("Marta asking model contoso-assistant on lab-gateway gets her rows only: the gateway exchanged her token",
                   code == 200 and rows(answer) == "ABS-1 ABS-2 ABS-3", f"HTTP {code}, rows {rows(answer)}: {str(answer)[-160:]}")
code, answer = via("ana")
s.check("Ana asking the same gets her row (ABS-7), not Marta's", code == 200 and rows(answer) == "ABS-7",
        f"HTTP {code}, rows {rows(answer)}: {str(answer)[-160:]}")
s.denial("model contoso-assistant on lab-gateway without a token gets 401", control=marta_gw,
         blocked=ask("", "What are my absences?", pod=client, url=GW + "/chat/completions")[0] == 401)
s.denial("an agents pod that isn't the gateway can't connect", control=marta_gw,
         blocked=s.curl(outsider, URL, "-o", "/dev/null", timeout=5)[0] == 0)
s.done()
