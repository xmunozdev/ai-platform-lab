#!/usr/bin/env python3
"""Landing page at lab.xmunoz.dev: a logged-out browser on the public path gets the lab home,
which links every hostname public-gateway's routes serve and Grafana; any other
method or path is refused; the page's pod reaches nothing (no Keycloak, no internet). The page's
content follows the repo (platform/experience/landing/test_gen.py)."""
import json, os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Browser, Smoke

LAB = "lab.xmunoz.dev"
s = Smoke("platform/experience/landing")

br = Browser(s, "smoke-landing-node")
kc = s.probe("identity", "smoke-landing-kc", {"lab.ai/keycloak-client": "true"})  # Keycloak admits it
inet = s.probe(s.NODE_NS, "smoke-landing-inet")  # no NetworkPolicy there: the internet control
s.ready(kc, inet)
if not br.start():
    s.bad("the public entry has a LoadBalancer IP and a certificate chain", f"LB '{br.lb}'")
res = ["--resolve", f"{LAB}:443:{br.lb}"]
get = lambda path="/", *a: br.get("anon", *res, *a, f"https://{LAB}{path}")
br.new_jar("anon")

# ---------------------------------------------------------------- the public page
routes = json.loads(s.out("-n", "platform", "get", "httproutes", "-o", "json") or "{}").get("items", [])
hosts = sorted({h for r in routes if any(p.get("name") == "public-gateway" for p in r["spec"].get("parentRefs", []))
                for h in r["spec"].get("hostnames", [])})
home = get()
for _ in range(10):  # a page change rolls the pod: the edge may need a few seconds for the new one
    if home.st == 200:
        break
    time.sleep(3)
    home = get()
missing = [h for h in hosts if f'href="https://{h}/' not in home.body]
grafana = re.search(r'<a href="(https://[^"]+)">Grafana</a>', home.body)
s.check("a logged-out browser at lab.xmunoz.dev gets the lab home, linking every public hostname and Grafana",
        home.st == 200 and "<title>AI Platform Lab" in home.body and LAB in hosts and not missing and bool(grafana),
        f"{home.brief()}; hosts {hosts}, missing {missing}, grafana linked: {bool(grafana)}")
walks = {p: (re.search(rf'<ol class="path" id="walk-{p}">.*?</ol>', home.body, re.S) or [""])[0] for p in ("marta", "ana")}
s.check("signed out, the walkthrough shows the same question answered for Marta (own absences) and Ana (every team's)",
        "calls <code>get_my_absences</code>" in walks["marta"] and "calls <code>get_team_absences</code>" in walks["ana"],
        f"{home.brief()}; walkthroughs {({p: len(w) for p, w in walks.items()})}")
codes = (get("/", "-X", "POST", "-d", "x=1").st, get("/admin").st, get("/index.html").st)
s.denial("lab.xmunoz.dev serves GET / only: POST → 405, any other path → 404", control=home.st == 200,
         blocked=codes == (405, 404, 404), why=str(codes))

# ---------------------------------------------------------------- the page's pod reaches nothing
name = s.out("-n", "portal", "get", "pods", "-l", "app=landing", "-o", "jsonpath={.items[0].metadata.name}")
pod = f"portal/{name}"
# The landing pod itself connects where its policies allow (cluster DNS over TCP), so a refusal below is the policy.
dns = bool(name) and s.tcp(pod, "kube-dns.kube-system.svc", 53)
ctl = (s.tcp(kc, "keycloak.identity.svc", 8080), s.tcp(inet, "1.1.1.1", 443))
s.denial("the landing pod can't reach Keycloak", control=dns and ctl[0],
         blocked=not s.tcp(pod, "keycloak.identity.svc", 8080),
         control_why=f"landing pod '{name}' reaches DNS: {dns}; a Keycloak client connects: {ctl[0]}")
if s.internet("a pod without NetworkPolicy reaches public 1.1.1.1:443 (the control below)", ctl[1]):
    s.check("the landing pod can't reach the internet (it does reach cluster DNS)",
            dns and not s.tcp(pod, "1.1.1.1", 443), f"landing pod '{name}' reaches DNS: {dns}")

s.flux_ready()
s.done()
