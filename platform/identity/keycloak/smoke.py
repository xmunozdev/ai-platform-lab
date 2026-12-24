#!/usr/bin/env python3
"""Keycloak + its Postgres (ADR 0016): realm contoso issues the tokens the gateway trusts and
swaps them only for contoso-hr through lab-gateway-exchange; the admin console and realm master
live on the public host (public-gateway proves the path, TOTP and lockout), and the NodePort answers
on the node's loopback only; only labelled clients reach Keycloak and only Keycloak
reaches Postgres; no secret leaks into a log; the nightly backup's copies are read by its own user alone and scripts/restore.sh brings a deleted user back; the realm survives Postgres and Keycloak restarts;
realm contoso drifted live (a client deleted, lab-cli's redirect URIs and scope changed) is put
back as in Git by Job keycloak-realm-contoso, which leaves Marta's user and password alone.
Secrets stay in a probe's env; values never reach this script's output."""
import json, os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Contoso, Smoke, jload, jwt_claims, secret_env, wait_until

I = "identity"
ISSUER = "https://auth.lab.xmunoz.dev/realms/lab-admin"
C_ISSUER = "https://auth.lab.xmunoz.dev/realms/contoso"
PUBLIC = "https://auth.lab.xmunoz.dev"
JOB = "keycloak-master-frontend-url"
RJOB = "keycloak-realm-contoso"
s = Smoke("platform/identity/keycloak")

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
    both = {}
    for user, groups in (("marta", "developer,employee"), ("ana", "employee,hr"), ("luis", "developer,employee,finance,manager")):
        c = jwt_claims(ct.mint(user))
        aud = c.get("aud") if isinstance(c.get("aud"), list) else [c.get("aud")]
        got = (c.get("iss"), "lab-gateway" in aud, c.get("exp", 0) - c.get("iat", 0),
               ",".join(sorted(c.get("realm_access", {}).get("roles", []))), ",".join(sorted(c.get("groups", []))))
        both[user] = s.check(f"{user}'s token: issuer contoso, aud lab-gateway, 5 min, no realm role, groups {groups} only",
                             got == (C_ISSUER, True, 300, "", groups), str(got))

    live_roles = {r["name"] for r in ct.adm("GET", "/roles") or []}
    s.check("realm contoso holds no business realm role: employee, hr, finance, manager and developer are groups only",
            bool(live_roles) and not live_roles & {"employee", "hr", "finance", "manager", "developer"}, str(sorted(live_roles)))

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
    xc = jwt_claims(ct.exchange(ct.mint("marta"))[1].get("access_token", ""))
    s.check("the token exchanged for contoso-hr carries Marta's groups developer, employee",
            sorted(xc.get("groups", [])) == ["developer", "employee"], str(xc.get("groups")))
    # A user in no group: Marta without hers is the case, her own token (above) the control.
    me = (ct.adm("GET", "/users?exact=true&username=marta") or [{}])[0].get("id", "")
    mine = ct.adm("GET", f"/users/{me}/groups") or []

    def membership(method):
        for g in mine:
            ct.adm(method, f"/users/{me}/groups/{g['id']}")

    if me and mine:
        s.on_exit(lambda: membership("PUT"))
        membership("DELETE")
    free = jwt_claims(ct.mint("marta"))
    membership("PUT")
    s.denial("a user in no group gets a token with no groups", control=both.get("marta") and bool(mine),
             blocked=bool(free) and not free.get("groups"), why=str(free.get("groups")))
    # A public client may not exchange; contoso-hr is the only audience on offer.
    for client, audience in (("lab-cli", "contoso-hr"), ("lab-gateway-exchange", "account")):
        code, got = exchange(client, audience)
        s.denial(f"an exchange as {client} for {audience} is refused", control=swapped,
                 blocked=code == 400 and got[0] == "invalid_request",
                 why=f"{code} {got}")

# ---------------------------------------------------------------- realm master on the public host; NodePort on loopback
code, body = s.curl(node, "http://127.0.0.1:30081/realms/master/.well-known/openid-configuration")
lo = code == 200
d = jload(body, {}) or {}
# keycloak-js loads its 3p-cookie iframe from the issuer's host: master must be on the console's host.
s.check("the master realm's issuer and login are on the public host, whatever URL was called",
        (d.get("issuer"), d.get("authorization_endpoint")) ==
        (f"{PUBLIC}/realms/master", f"{PUBLIC}/realms/master/protocol/openid-connect/auth"), f"{code} {d.get('issuer')}")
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
s.denial("Keycloak reaches no in-cluster pod but Postgres (an open target on 443 is unreachable)", control=tgt_ok and pg_ok,
         blocked=not ktcp(tip, 443), control_why="the target isn't reachable from the control pod")
s.denial("an unlabelled probe can't reach Keycloak or Postgres", control=kc_ok and pg_ok,
         blocked=not s.tcp(none, "keycloak", 8080) and not s.tcp(none, "keycloak-postgres", 5432))

# ---------------------------------------------------------------- realm contoso from Git
def rerun_reconcile():
    """Runs a copy of Job keycloak-realm-contoso (what Flux does when the realm file changes)."""
    tpl = ((jload(s.out("-n", I, "get", "job", RJOB, "-o", "json"), {}) or {}).get("spec") or {}).get("template") or {}
    labels = (tpl.get("metadata") or {}).get("labels") or {}
    tpl["metadata"] = {"labels": {k: v for k, v in labels.items() if "controller-uid" not in k and "job-name" not in k}}
    name = RJOB + "-smoke"
    s.k("-n", I, "delete", "job", name, "--ignore-not-found", "--wait=true", timeout=90)
    s.on_exit(lambda: s.k("-n", I, "delete", "job", name, "--ignore-not-found", timeout=90))
    job = {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "namespace": I},
           "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 300, "template": tpl}}
    s.k("apply", "-f", "-", input=json.dumps(job))
    return s.k("-n", I, "wait", "job/" + name, "--for=condition=complete", "--timeout=300s", timeout=330)[0] == 0


if not started:
    s.skip("realm contoso drifted live is put back as in Git", "control: the smoke's admin probe isn't up")
else:
    lc = (ct.adm("GET", "/clients?clientId=lab-cli") or [{}])[0]
    pa = ct.adm("GET", "/roles/platform-admin") or {}
    marta = (ct.adm("GET", "/users?exact=true&username=marta") or [{}])[0]
    drifted = bool(lc.get("id") and pa.get("name") and marta.get("id"))
    if drifted:
        ct.adm("PUT", f"/clients/{lc['id']}", {**lc, "redirectUris": ["http://drift.invalid/*"]})
        ct.adm("DELETE", f"/clients/{lc['id']}/scope-mappings/realm", [pa])
        for c in ct.adm("GET", "/clients?clientId=contoso-hr") or []:
            ct.adm("DELETE", "/clients/" + c["id"])
        first = marta.get("firstName", "")
        ct.adm("PUT", f"/users/{marta['id']}", {**marta, "firstName": "Smoke-kept"})
        s.on_exit(lambda: ct.adm("PUT", f"/users/{marta['id']}", {**marta, "firstName": first}))
    ran = drifted and rerun_reconcile()
    lc = (ct.adm("GET", "/clients?clientId=lab-cli") or [{}])[0]
    scope = sorted(r["name"] for r in ct.adm("GET", f"/clients/{lc.get('id')}/scope-mappings/realm") or [])
    back = (bool(ct.adm("GET", "/clients?clientId=contoso-hr")), lc.get("redirectUris"), "platform-admin" in scope)
    restored = s.check("realm contoso drifted live (contoso-hr deleted, lab-cli's redirect URIs and scope changed) is "
                       "back as in Git after Job keycloak-realm-contoso runs", ran and back == (True, ["http://127.0.0.1/*"], True),
                       f"drifted {drifted}, job ran {ran}: {back}")
    after = (ct.adm("GET", "/users?exact=true&username=marta") or [{}])[0]
    s.denial("that reconcile leaves users alone: Marta's console-set first name stays and her password still signs in",
             control=restored, blocked=after.get("firstName") == "Smoke-kept" and bool(ct.mint("marta")),
             why=f"first name {after.get('firstName')!r}")
    rlogs = s.out("-n", I, "logs", "-l", "job-name=" + RJOB + "-smoke", "--tail=-1")
    leaked = [k for k in ("keycloak-gateway-exchange", "keycloak-open-webui",
                          "jira-digest-agent-client", "keycloak-bootstrap-client") if (v := s.secret(I, k, "client-secret")) and v in rlogs]
    s.check("the reconcile Job's log names what it did and holds no client secret or token",
            "match the file" in rlogs and not leaked and "access_token" not in rlogs, f"leaked {leaked}: {rlogs[-200:]}")

# ---------------------------------------------------------------- no secret in the Job's log
logs = s.out("-n", I, "logs", "-l", "job-name=" + JOB, "--tail=-1", "--prefix")
admin_pw = s.secret(I, "keycloak-admin", "password")
boot_cs = s.secret(I, "keycloak-bootstrap-client", "client-secret")
s.check(f"Job {JOB}'s log holds no token, no client secret and not the admin password",
        logs and admin_pw and boot_cs and admin_pw not in logs and boot_cs not in logs and "access_token" not in logs
        and "Bearer" not in logs,
        "empty log" if not logs else "leak")

# ---------------------------------------------------------------- nightly backup
def backup(tag):
    """Runs CronJob keycloak-backup now: (it completed, its log)."""
    job = "smoke-backup-" + tag
    drop = lambda: s.k("-n", I, "delete", "job", job, "--ignore-not-found", "--wait=true", timeout=90)
    drop()
    s.on_exit(drop)
    s.k("-n", I, "create", "job", job, "--from=cronjob/keycloak-backup")
    ok = s.k("-n", I, "wait", "job/" + job, "--for=condition=complete", "--timeout=120s", timeout=150)[0] == 0
    return ok, s.out("-n", I, "logs", "job/" + job, "--tail=-1")


saved, blog = backup("core")
owner, other = (s.probe(I, "smoke-backup-" + n, {"role": "other"}, uid=u, claim="keycloak-backup") for n, u in (("owner", 70), ("other", 65534)))
s.ready(owner, other, settle=False)
READ = "for f in $(find /claim -name '*.dump'); do head -c 5 $f; done"
copies = s.sh(owner, READ)[1]
copied = s.check("the nightly backup job saves a copy of Keycloak's database on a volume of its own",
                 saved and "PGDMP" in copies, f"completed {saved}: {blog[-200:]}; read {copies[-80:]!r}")
got = s.sh(other, READ + "; cat /claim/keycloak/* | head -c 5")[1]
s.denial("another user mounting the same volume reads no copy", control=copied, blocked="PGDMP" not in got and "denied" in got, why=got[-160:])
s.flux_ready()
s.core_ends()

# ---------------------------------------------------------------- restore
RESTORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "scripts", "restore.sh")
KEEPER = {"username": "smoke-restore", "enabled": True}
kept = lambda: [u["id"] for u in ct.adm("GET", "/users?exact=true&username=smoke-restore") or []]
drop_kept = lambda: [ct.adm("DELETE", "/users/" + u) for u in kept()]
drop_kept()
s.on_exit(drop_kept)
made = ct.admin("POST", "/contoso/users", KEEPER)[0] == 201
saved, blog = backup("full")
drop_kept()
gone = made and saved and not kept()
rc, rlog = s.run([RESTORE, "keycloak"], timeout=900)
back = wait_until(kept, 120, step=5) if gone else []
s.check("a user deleted after the backup is back after scripts/restore.sh keycloak", gone and rc == 0 and bool(back),
        f"made {made}, saved {saved}, gone {gone}, restore exit {rc}: {rlog[-300:]}")
rc, rlog = s.run([RESTORE, "keycloak", "no-such-copy"], timeout=900)
s.denial("restoring a copy that doesn't exist fails, and Keycloak comes back with its data", control=bool(back),
         blocked=rc != 0 and "no copy" in rlog and bool(wait_until(kept, 420, step=5)), why=f"exit {rc}: {rlog[-300:]}")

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
