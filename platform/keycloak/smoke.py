#!/usr/bin/env python3
"""Keycloak + its Postgres (ADR 0016): realm contoso issues the tokens the gateway trusts and
swaps them only for contoso-hr through lab-gateway-exchange; the admin console answers on the
node's loopback (the SSH tunnel) only; only labelled clients reach Keycloak and only Keycloak
reaches Postgres; no secret leaks into a log; the realm survives Postgres and Keycloak restarts.
Secrets stay in a probe's env; values never reach this script's output."""
import os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, jwt_claims, secret_env, wait_until

I = "identity"
ISSUER = "https://auth.lab.xmunoz.dev/realms/lab-admin"
C_ISSUER = "https://auth.lab.xmunoz.dev/realms/contoso"
TUNNEL = "http://localhost:8081"
JOB = "keycloak-master-frontend-url"
s = Smoke("platform/keycloak")

gx = secret_env("GX", "keycloak-gateway-exchange", "client-secret")
ct = Contoso(s, "kc")
none = s.probe(I, "smoke-none", {"role": "other"})
target = s.probe(I, "smoke-target", {"smoke-role": "egress-target"}, cmd=("httpd", "-f", "-p", "443", "-h", "/tmp"),
                 pod_security={"sysctls": [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]})
ctl = s.probe(I, "smoke-egress-ctl", {"smoke-role": "egress-control"})
node = s.probe(s.NODE_NS, "smoke-kc-node", image=s.CURL, host_network=True)  # "on the VM", where the tunnel lands
s.ready(none, target, ctl, node, settle=False)
started = ct.start(extra_env=[gx])  # its probe is the labelled Keycloak client below
kc = ct.pod

# ---------------------------------------------------------------- tokens of realm contoso
code, body = wait_until(lambda: (lambda r: r if r[0] == 200 else None)(
    s.curl(kc, "http://keycloak:8080/realms/lab-admin/.well-known/openid-configuration")), 30, step=5) or (0, "")
s.check("the in-cluster Service answers with the public issuer of lab-admin",
        (jload(body, {}) or {}).get("issuer") == ISSUER, f"{code} {body[-160:]}")
if not started:
    s.bad("realm contoso issues tokens", "couldn't create the smoke's direct-grant copy of lab-cli")
else:
    for user, roles in (("marta", "employee"), ("ana", "employee,hr"), ("luis", "employee,finance,manager")):
        c = jwt_claims(ct.mint(user))
        aud = c.get("aud") if isinstance(c.get("aud"), list) else [c.get("aud")]
        got = (c.get("iss"), "lab-gateway" in aud, c.get("exp", 0) - c.get("iat", 0),
               ",".join(sorted(c.get("realm_access", {}).get("roles", []))))
        s.check(f"{user}'s token: issuer contoso, aud lab-gateway, 5 min, realm roles {roles} only",
                got == (C_ISSUER, True, 300, roles), str(got))

    def exchange(client, audience):
        """RFC 8693 exchange of a fresh token of Marta's: (status, (aud, her sub, <= 5 min) or the error)."""
        tok = ct.mint("marta")
        code, d = ct.exchange(tok, client, audience)
        if "access_token" in d:
            c = jwt_claims(d["access_token"])
            return code, (c.get("aud"), c.get("sub") == jwt_claims(tok).get("sub"), 0 < c.get("exp", 0) - c.get("iat", 0) <= 300)
        return code, (d.get("error"), d.get("error_description", ""))

    code, got = exchange("lab-gateway-exchange", "contoso-hr")
    swapped = s.check("lab-gateway-exchange swaps Marta's token for aud contoso-hr, her sub, at most 5 min",
                      (code, got) == (200, ("contoso-hr", True, True)), f"{code} {got}")
    # A public client may not exchange; contoso-hr is the only audience on offer.
    for client, audience in (("lab-cli", "contoso-hr"), ("lab-gateway-exchange", "account")):
        code, got = exchange(client, audience)
        s.denial(f"an exchange as {client} for {audience} is refused", control=swapped,
                 blocked=code == 400 and got[0] == "invalid_request",
                 why=f"{code} {got}")

# ---------------------------------------------------------------- admin console via the tunnel only
code, page = s.curl(node, "http://127.0.0.1:30081/admin/master/console/")
lo = s.check("from the node, 127.0.0.1:30081 serves the admin console", code == 200, f"{code} {page[-160:]}")
# keycloak-js loads its 3p-cookie iframe from authServerUrl: on any other host the console hangs.
urls = dict(re.findall(r'"(authUrl|authServerUrl|serverBaseUrl|adminBaseUrl)": *"([^"]*)"', page))
s.check("every URL the console hands the browser is on the tunnel",
        len(urls) == 4 and set(urls.values()) == {TUNNEL}, str(urls))
code, body = s.curl(node, "http://127.0.0.1:30081/realms/master/.well-known/openid-configuration")
d = jload(body, {}) or {}
s.check("the master realm's login is on the tunnel", (d.get("issuer"), d.get("authorization_endpoint")) ==
        (f"{TUNNEL}/realms/master", f"{TUNNEL}/realms/master/protocol/openid-connect/auth"), f"{code} {d.get('issuer')}")
ips = s.out("get", "nodes", "-o", "jsonpath={.items[0].status.addresses[?(@.type==\"InternalIP\")].address}").split()
for ip in ips or ["<none>"]:
    host = f"[{ip}]" if ":" in ip else ip
    rc, out = s.sh(node, 'curl -gs -m 5 -o /dev/null "http://$1:30081/admin/"; echo "rc=$?"', host)
    s.denial(f"the node's InternalIP {ip}:30081 refuses the connection", control=lo and bool(ips),
             blocked=out.endswith("rc=7"), why=out[-80:], control_why="127.0.0.1:30081 doesn't answer")

# ---------------------------------------------------------------- NetworkPolicies
ktcp = lambda host, port: s.k("-n", I, "exec", "deploy/keycloak", "-c", "keycloak", "--", "bash", "-c",
                              'timeout 5 bash -c "</dev/tcp/$1/$2" 2>/dev/null && echo OPEN || echo CLOSED', "t", host,
                              str(port))[1].endswith("OPEN")
kc_ok = bool(kc) and s.curl(kc, "http://keycloak:8080/realms/lab-admin", "-o", "/dev/null")[0] == 200
pg_ok = ktcp("keycloak-postgres", 5432)
tip = s.out("-n", I, "get", "pod", "smoke-target", "-o", "jsonpath={.status.podIP}")
tgt_ok = bool(tip) and s.tcp(ctl, tip, 443)
# smoke-egress-ctl's own egress allows both: only their ingress stops it.
s.denial("Keycloak rejects an unlabelled pod whose egress allows it", control=kc_ok and tgt_ok,
         blocked=not s.tcp(ctl, "keycloak", 8080), control_why="a labelled client can't reach Keycloak")
s.denial("Postgres rejects a pod other than Keycloak whose egress allows it", control=pg_ok and tgt_ok,
         blocked=not s.tcp(ctl, "keycloak-postgres", 5432), control_why="Keycloak can't reach Postgres")
s.denial("Keycloak reaches nothing but Postgres (an open in-cluster target is unreachable)", control=tgt_ok and pg_ok,
         blocked=not ktcp(tip, 443), control_why="the target isn't reachable from the control pod")
s.denial("an unlabelled probe can't reach Keycloak or Postgres", control=kc_ok and pg_ok,
         blocked=not s.tcp(none, "keycloak", 8080) and not s.tcp(none, "keycloak-postgres", 5432))

# ---------------------------------------------------------------- no secret in the Job's log
logs = s.out("-n", I, "logs", "-l", "job-name=" + JOB, "--tail=-1", "--prefix")
admin_pw = s.secret(I, "keycloak-admin", "password")
s.check(f"Job {JOB}'s log holds no token and not the admin password",
        logs and admin_pw and admin_pw not in logs and "access_token" not in logs and "Bearer" not in logs,
        "empty log" if not logs else "leak")
s.flux_ready()

# ---------------------------------------------------------------- restart test (last)
def persist(method, body=None):
    if method == "DELETE":
        found = ct.admin("GET", "/lab-admin/clients?clientId=smoke-persist")[1] or []
        return [ct.admin("DELETE", "/lab-admin/clients/" + c["id"]) for c in found]
    return ct.admin(method, "/lab-admin/clients" + ("" if body else "?clientId=smoke-persist"), body)


persist("DELETE")  # leftover of an interrupted run
code, _ = persist("POST", {"clientId": "smoke-persist", "enabled": False, "publicClient": True, "standardFlowEnabled": False})
if code != 201:
    s.bad("realm lab-admin survives a Postgres and a Keycloak restart", f"couldn't create a test client ({code})")
else:
    s.on_exit(lambda: persist("DELETE"))
    for app in ("keycloak-postgres", "keycloak"):
        old = s.out("-n", I, "get", "pods", "-l", "app=" + app, "-o", "jsonpath={.items[0].metadata.name}")
        s.k("-n", I, "delete", "pod", old, "--timeout=120s", timeout=150)
        wait_until(lambda: (lambda p: p and old not in p)(s.out("-n", I, "get", "pods", "-l", "app=" + app, "-o",
                                                               "jsonpath={.items[*].metadata.name}")), 180)
        s.k("-n", I, "wait", "pod", "-l", "app=" + app, "--for=condition=Ready", "--timeout=420s", timeout=450)
    found = wait_until(lambda: len(persist("GET")[1] or []) == 1, 150, step=5)
    s.check("realm lab-admin and a client created before survive a Postgres and a Keycloak restart", found,
            "the client is gone")
s.done()
