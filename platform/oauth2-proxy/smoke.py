#!/usr/bin/env python3
"""oauth2-proxy, the Keycloak login (password + TOTP) in front of Open WebUI at code.lab
(ADRs 0016, 0018): nothing reaches Open WebUI without a session; a new user enrols TOTP and
lands on Open WebUI with a host-only, Secure, HttpOnly, SameSite=Lax session of at most 12 h;
Keycloak refuses its client's login without PKCE; a wrong TOTP gets no session; oauth2-proxy reaches only Keycloak (in-cluster, no hairpin through the
public entry) and Open WebUI, and only the public-gateway proxy reaches it. The browser is a
hostNetwork curl pod on the public path; the login uses a throwaway lab-admin user."""
import os, secrets, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import AUTH, CODE, Browser, Smoke, totp

A, P, I = "agents", "platform", "identity"
ISSUER = f"https://{AUTH}/realms/lab-admin"
USER, EMAIL = "smoke-o2p", "smoke-o2p@contoso.example"
s = Smoke("platform/oauth2-proxy")

br = Browser(s, "smoke-o2p-node")
# oauth2-proxy's policy labels, without `app`, so Service oauth2-proxy doesn't select it.
o2p = s.probe(A, "smoke-o2p", {"app.kubernetes.io/name": "oauth2-proxy", "lab.ai/keycloak-client": "true",
                               "lab.ai/chat-client": "true"})
none = s.probe(A, "smoke-o2p-none", {"role": "other"})
# The public-gateway proxy's policy label, without the ones its Service selects.
edge = s.probe(P, "smoke-o2p-edge", {"gateway.networking.k8s.io/gateway-name": "public-gateway"})
ctl = s.probe(A, "smoke-o2p-ctl", {"smoke-role": "egress-control"})  # its egress allows oauth2-proxy (e2e/)
s.ready(o2p, none, edge, ctl)
if not br.start():
    s.bad("the public entry has a LoadBalancer IP and a certificate chain", f"LB '{br.lb}'")

# ---------------------------------------------------------------- no session: login first
r = br.get("anon", f"https://{CODE}/")
q = r.query
s.check("without a session, code.lab redirects to Keycloak's login for opencode-web with a PKCE S256 challenge",
        (r.st, r.loc.split("?")[0], q.get("client_id"), q.get("code_challenge_method"), len(q.get("code_challenge", "")) >= 43,
         q.get("redirect_uri")) == (302, ISSUER + "/protocol/openid-connect/auth", "opencode-web", "S256", True,
                                    f"https://{CODE}/oauth2/callback"), r.brief())
got = r.cookie_check(r"__Host-oauth2_proxy[^=]*csrf")
s.check("the login's CSRF cookie is host-only (__Host-, no Domain), Secure, HttpOnly, SameSite=Lax", got == "ok", got)
# Keycloak itself requires PKCE from opencode-web: the same auth request without a challenge is refused.
auth = (f"{ISSUER}/protocol/openid-connect/auth?client_id=opencode-web&response_type=code&scope=openid&state=smoke"
        f"&redirect_uri=https%3A%2F%2F{CODE}%2Foauth2%2Fcallback")
with_pkce = br.get("pkce", auth + "&code_challenge_method=S256&code_challenge=" + "A" * 43)
without = br.get("nopkce", auth)
s.denial("Keycloak refuses an opencode-web login without a PKCE challenge", control=bool(with_pkce.form("password")),
         blocked=(without.st, without.loc.split("?")[0], without.query.get("error"))
         == (302, f"https://{CODE}/oauth2/callback", "invalid_request"),
         why=without.brief(), control_why="with a challenge no login page: " + with_pkce.brief())
leaked = {}
for p in ("/api/models", "/api/config", "/api/v1/chats/", "/api/v1/auths/"):
    r = br.get("anon", "-H", f"X-Forwarded-Email: {EMAIL}", f"https://{CODE}{p}")
    # oauth2-proxy's API 401 is an empty JSON object; Open WebUI's 401s carry {"detail": ...}.
    if r.st not in (401, 302) or r.body.strip() not in ("", "{}"):
        leaked[p] = r.st
r = br.get("anon", f"https://{CODE}/c/some-chat")
if not (r.st == 302 and r.loc.startswith(ISSUER + "/protocol/openid-connect/auth?")):
    leaked["/c/some-chat"] = r.st
s.check("without a session nothing reaches Open WebUI, not even with a forged X-Forwarded-Email", not leaked, str(leaked))

# ---------------------------------------------------------------- the login
pw = f"Smoke-{secrets.token_hex(12)}"
br.user("delete", USER)  # left by a killed run
if not br.user("create", USER, EMAIL, pw):
    s.bad("a new lab-admin user logs in with TOTP enrolment", "couldn't create the throwaway user")
    step = ""
else:
    s.on_exit(lambda: br.user("delete", USER))
    step, seed, cb, r = br.login("user", USER, pw)
    s.check("a new lab-admin user logs in (password), enrols TOTP from the page's secret and lands on Open WebUI",
            step == "home", f"stopped after '{step}': {r.brief()}")
if step == "home":
    got = cb.cookie_check(r"__Host-oauth2_proxy(_\d+)?=", 43200)
    s.check("the session cookie is host-only (__Host-, no Domain), Secure, HttpOnly, SameSite=Lax, at most 12 h",
            got == "ok", got)
    # The enrolled user, right password, wrong code.
    br.new_jar("wrong")
    r = br.follow("wrong", br.get("wrong", f"https://{CODE}/"))
    r = br.follow("wrong", br.submit("wrong", "password", r, username=USER, password=pw))
    if not r.form("otp"):
        s.bad("a wrong TOTP gets no session", "no OTP page after the password: " + r.brief())
    else:
        r = br.follow("wrong", br.submit("wrong", "otp", r, otp="%06d" % ((int(totp(seed)) + 500000) % 1000000)))
        after = br.get("wrong", f"https://{CODE}/")
        s.check("a wrong TOTP stays on Keycloak's OTP page and gets no session",
                r.st == 200 and r.form("otp") and not r.loc and after.st == 302 and after.loc.startswith(ISSUER + "/"),
                f"OTP answer {r.brief()}, then {after.brief()}")
else:
    s.skip("the session cookie and a wrong TOTP", "control: the login failed")

# ---------------------------------------------------------------- network
kc = s.tcp(o2p, "keycloak.identity.svc.cluster.local", 8080)
ow = s.tcp(o2p, "open-webui", 8080)
s.check("a pod with oauth2-proxy's labels reaches Keycloak and Open WebUI", kc and ow, f"keycloak={kc} open-webui={ow}")
# No hairpin: the login's code is redeemed in-cluster, never through the public entry.
resolves = s.sh(o2p, 'nslookup "$1" >/dev/null 2>&1 && echo yes', AUTH)[1].endswith("yes")
s.denial("oauth2-proxy can't take the public path (LoadBalancer IP or auth's name on 443)",
         control=bool(br.lb) and s.tcp(br.pod, br.lb, 443) and resolves,
         blocked=not s.tcp(o2p, br.lb, 443) and not s.tcp(o2p, AUTH, 443),
         control_why="the node can't reach the LoadBalancer, or auth doesn't resolve in the probe")
others = [(f"lab-gateway.{P}.svc.cluster.local", 80), ("otel-collector.observability.svc.cluster.local", 4317),
          (f"keycloak-postgres.{I}.svc.cluster.local", 5432), ("kubernetes.default.svc", 443)]
reached = [f"{h}:{p}" for h, p in others if s.tcp(o2p, h, p)]
s.denial("oauth2-proxy reaches nothing else (lab-gateway, the collector, Postgres, the API server)",
         control=kc, blocked=not reached, why=" ".join(reached))
if s.internet("the node reaches 1.1.1.1:443", s.tcp(br.pod, "1.1.1.1", 443)):
    s.check("oauth2-proxy has no internet egress", not s.tcp(o2p, "1.1.1.1", 443), "reached 1.1.1.1:443")
up = s.tcp(edge, f"oauth2-proxy.{A}.svc.cluster.local", 4180)
s.denial("an unlabelled probe can't reach oauth2-proxy", control=up, blocked=not s.tcp(none, "oauth2-proxy", 4180),
         control_why="the public-gateway proxy can't either")
s.denial("oauth2-proxy's ingress rejects an unlabelled pod whose egress allows it", control=up,
         blocked=not s.tcp(ctl, "oauth2-proxy", 4180), control_why="the public-gateway proxy can't either")
s.flux_ready()
s.done()
