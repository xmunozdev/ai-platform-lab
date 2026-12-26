#!/usr/bin/env python3
"""The namespace baseline holds: admission gives defaults, rejects pods over the LimitRange or
the quota and privileged pods, and warns on pods that only break `restricted`; DNS works and
default-deny blocks pod-to-pod and internet traffic. Admission pods are server-side dry runs."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "lib"))
from smoke import Smoke

NAMESPACES = ["platform", "identity", "tools", "agents", "observability", "portal", "data", "cert-manager", "flux-system"]
NGINX = "nginxinc/nginx-unprivileged:1.29-alpine"
s = Smoke("infra/k3s")


def dry_pod(ns, extra):
    """(rc, the admitted pod's JSON, warnings and errors) of a server-side dry run."""
    c = {"name": "c", "image": s.BUSYBOX, "command": ["true"], **extra}
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "smoke-k3s", "namespace": ns},
           "spec": {"restartPolicy": "Never", "containers": [c]}}
    return s.k_split("create", "--dry-run=server", "-f", "-", "-o", "json", input=json.dumps(pod))


def mi(q):
    """Memory quantity -> Mi, rounded up."""
    units = {"Gi": 1024, "Mi": 1, "Ki": 1 / 1024, "G": 1e9 / 2**20, "M": 1e6 / 2**20, "k": 1e3 / 2**20, "": 1 / 2**20}
    num = q.rstrip("GMKik")
    return -int(-float(num) * units[q[len(num):]] // 1)


for ns in NAMESPACES:
    rc, out, warn = dry_pod(ns, {})
    if rc:
        s.bad(f"{ns}: a pod without resources is admitted", warn[-200:])
        s.skip(f"{ns}: rejections", "the plain pod wasn't admitted, so a rejection proves nothing")
        continue
    obj = json.loads(out)
    res = obj["spec"]["containers"][0]["resources"]  # lint-ok: the defaults admission gave the dry-run pod
    got = f'{res["requests"]["cpu"]}/{res["requests"]["memory"]} {res["limits"]["cpu"]}/{res["limits"]["memory"]}'
    s.check(f"{ns}: a pod without resources gets 50m/64Mi, 500m/256Mi", got == "50m/64Mi 500m/256Mi", got)
    s.check(f"{ns}: a pod breaking only `restricted` is admitted with a warning",
            'would violate PodSecurity "restricted' in warn, "no warning")
    rc, _, err = dry_pod(ns, {"resources": {"limits": {"memory": "3Gi"}}})
    s.check(f"{ns}: a pod asking 3Gi memory is rejected", rc and "maximum memory usage" in err, err[-200:] or "admitted")
    q = s.get("-n", ns, "resourcequota", "memory").get("status", {})
    over = mi(q.get("hard", {}).get("limits.memory", "0")) - mi(q.get("used", {}).get("limits.memory", "0")) + 1
    if over > 2048:
        s.skip(f"{ns}: a pod above the remaining quota is rejected", f"{over}Mi would break the 2Gi LimitRange max first")
    else:
        rc, _, err = dry_pod(ns, {"resources": {"limits": {"memory": f"{over}Mi"}}})
        s.check(f"{ns}: a pod above the remaining quota ({over}Mi) is rejected", rc and "exceeded quota" in err,
                err[-200:] or "admitted")
    rc, _, err = dry_pod(ns, {"securityContext": {"privileged": True}})
    s.check(f"{ns}: a privileged pod is rejected", rc and 'violates PodSecurity "baseline' in err, err[-200:] or "admitted")

# Network: a client in tools, web servers in platform and tools, a control client in lab-smoke
# (no NetworkPolicy there). Each server answering itself is the control for "can't reach it".
client = s.probe("tools", "smoke-client")
control = s.probe(s.NODE_NS, "smoke-control")
web = {ns: s.probe(ns, "smoke-web", image=NGINX, cmd=("nginx", "-g", "daemon off;"), mem="64Mi", uid=101)
       for ns in ("platform", "tools")}
if down := s.ready(client, control, *web.values()):
    s.bad("the network probe pods are Ready", " ".join(down))
rc, out = s.sh(client, "nslookup kubernetes.default.svc.cluster.local && echo RESOLVED")
s.check("a pod in tools resolves kubernetes.default.svc.cluster.local", "RESOLVED" in out, out[-160:])
for ns, pod in web.items():
    ip = s.out("-n", ns, "get", "pod", "smoke-web", "-o", "jsonpath={.status.podIP}")
    fetch = lambda p, ip=ip: "Welcome to nginx" in s.sh(p, 'wget -qO- -T 5 "http://$1:8080"', ip)[1]
    s.denial(f"tools can't reach a web server in {ns}", control=bool(ip) and fetch(pod), blocked=not fetch(client),
             control_why="the server doesn't answer itself")
# busybox wget notes on stderr that it skips TLS validation: look for the marker line, not the last line.
inet = lambda p: "REACHED" in s.sh(p, "wget -q -T 10 -O /dev/null https://example.com && echo REACHED")[1].splitlines()
if s.internet("a control pod in lab-smoke reaches https://example.com", inet(control)):
    s.check("tools can't reach the internet", not inet(client), "reached https://example.com")
s.flux_ready()
s.done()
