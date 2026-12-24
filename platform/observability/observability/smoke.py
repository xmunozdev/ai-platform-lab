#!/usr/bin/env python3
"""OTel collector: a labelled client's span reaches the export target (the Jaeger stand-in);
unlabelled pods can't send; the collector reaches public 443 but no private IP; the exporter's
password is in no log, ConfigMap or chart value; a container's memory and CPU against its limits reach
the export target, with an identity that reads those numbers and nothing else."""
import os, secrets, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke, jload, wait_until

O = "observability"
SEL = "app.kubernetes.io/name=opentelemetry-collector,app.kubernetes.io/instance=otel-collector"
FAKE_PASSWORD = "fake-e2e-otlp-password"  # e2e/secrets.yaml
s = Smoke("platform/observability/observability")

client = s.probe("tools", "smoke-otel-client", {"lab.ai/otel-client": "true"}, image=s.CURL)
none = s.probe("tools", "smoke-otel-none", {"role": "other"})
# Collector-labelled, but not selected by the collector Service (it lacks the chart's labels).
egress = s.probe(O, "smoke-otel-egress", {"lab.ai/otel-collector": "true"}, image=s.CURL)
# A private target on 443 and a pod whose egress may reach the collector and the target (e2e/).
target = s.probe(O, "smoke-target", {"smoke-role": "egress-target"}, cmd=("httpd", "-f", "-p", "443", "-h", "/tmp"),
                 pod_security={"sysctls": [{"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}]})
ctl = s.probe(O, "smoke-egress-ctl", {"smoke-role": "egress-control"})
s.ready(client, none, egress, target, ctl)

tid, sid, now = secrets.token_hex(16), secrets.token_hex(8), int(time.time())
span = ('{"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"lab-smoke"}}]},'
        f'"scopeSpans":[{{"scope":{{"name":"lab-smoke"}},"spans":[{{"traceId":"{tid}","spanId":"{sid}","name":"smoke",'
        f'"kind":1,"startTimeUnixNano":"{now}000000000","endTimeUnixNano":"{now}100000000"}}]}}]}}]}}')
code, body = s.curl(client, f"http://otel-collector.{O}.svc:4318/v1/traces", "--retry", "3", "--retry-all-errors",
                    "-H", "Content-Type: application/json", "-d", span)
sent = s.check("a labelled client in tools sends a span to :4318", code == 200, f"{code} {body[-160:]}")
trace = wait_until(lambda: (jload(s.raw(f"/api/v1/namespaces/{O}/services/http:jaeger:16686/proxy/api/traces/{tid}"), {})
                            or {}).get("data"), 30)
s.check("the span reaches the export target (Jaeger stand-in) by its trace ID", bool(trace), "not found")

for port in (4317, 4318):
    svc = f"otel-collector.{O}.svc"
    s.denial(f"an unlabelled tools pod can't reach the collector on {port}", control=sent,
             blocked=not s.tcp(none, svc, port))
    # smoke-egress-ctl's own egress allows the collector: only the collector's ingress stops it.
    s.denial(f"the collector's ingress rejects an unlabelled pod whose egress allows {port}", control=sent,
             blocked=not s.tcp(ctl, svc, port))

s.internet("a collector-labelled pod reaches public 1.1.1.1:443", s.tcp(egress, "1.1.1.1", 443))
tip = s.out("-n", O, "get", "pod", "smoke-target", "-o", "jsonpath={.status.podIP}")
s.denial("a collector-labelled pod can't reach a private pod IP on 443", control=bool(tip) and s.tcp(ctl, tip, 443),
         blocked=not s.tcp(egress, tip, 443), control_why="the target isn't reachable from the control pod")

POD_METRICS = {"container.memory.working_set", "container.memory.usage", "k8s.container.memory_limit_utilization",
               "container.cpu.usage", "k8s.container.cpu_limit_utilization"}
pod = s.out("-n", O, "get", "pods", "-l", SEL, "-o", "jsonpath={.items[0].metadata.name}")


def exported():
    """What is missing from the e2e exporter's log of the collector's own container."""
    log = s.out("-n", O, "logs", "-l", SEL, "--tail=-1")
    names = {l.split("-> Name: ")[1].strip() for l in log.splitlines() if "-> Name: " in l}
    return POD_METRICS - names | ({"the pod's name"} if f"k8s.pod.name: Str({pod})" not in log else set())


wait_until(lambda: not exported(), 90)
s.check("the collector's own memory and CPU, and their share of its limits, reach the exporter by pod name",
        pod and not exported(), f"missing: {sorted(exported())}")

node = s.get("nodes")["items"][0]
name, addresses = node["metadata"]["name"], node["status"]["addresses"]
node_ip = next(a["address"] for a in addresses if a["type"] == "InternalIP")
s.sh(egress, "cat >/tmp/ca.crt", input=s.out("-n", O, "get", "configmap", "kube-root-ca.crt", "-o", r"jsonpath={.data.ca\.crt}"))
auth = ("-H", "Authorization: Bearer " + s.out("-n", O, "create", "token", "otel-collector").strip())
kubelet = lambda path: s.curl(egress, f"https://{name}:10250{path}", "--cacert", "/tmp/ca.crt",
                              "--resolve", f"{name}:10250:{node_ip}", *auth)[0]
stats = kubelet("/stats/summary")
refused = {p: kubelet(p) for p in (f"/containerLogs/{O}/{pod}/opentelemetry-collector", "/logs/", "/configz")}
s.denial("the collector's identity reads usage from the kubelet, whose certificate the cluster's CA signed, but no logs or settings", control=stats == 200,
         blocked=set(refused.values()) == {403}, why=str(refused), control_why=f"/stats/summary: {stats}")
api = {what: s.run(["kubectl", "--context", s.ctx, "--as", f"system:serviceaccount:{O}:otel-collector", "get", what, "-A"])
       for what in ("pods", "secrets")}
s.denial("the collector's identity can't list pods or Secrets at the API server", control=stats == 200,
         blocked=all(rc and "Forbidden" in out for rc, out in api.values()), why="answered",
         control_why="the identity doesn't work at the kubelet either")
s.denial("a pod without the collector's label can't reach the kubelet", control=stats == 200 and s.tcp(ctl, tip, 443),
         blocked=not s.tcp(ctl, node_ip, 10250), control_why="the kubelet doesn't answer or the pod reaches nothing")

logs = s.out("-n", O, "logs", "-l", SEL, "--tail=-1")
cm = s.out("-n", O, "get", "configmap", "otel-collector", "-o", "jsonpath={.data.relay}")
helm = lambda *a: s.run(["helm", "--kube-context", s.ctx, "-n", O, *a])[1]
seen = logs + cm + helm("get", "values", "otel-collector", "--all", "-o", "json") + helm("get", "manifest", "otel-collector")
s.check("the exporter's password is in no log, ConfigMap or chart value", logs and FAKE_PASSWORD not in seen,
        "no logs" if not logs else "found")
s.flux_ready()
s.done()
