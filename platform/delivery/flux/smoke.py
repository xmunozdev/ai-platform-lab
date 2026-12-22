#!/usr/bin/env python3
"""Flux (ADR 0021): only Flux's controllers reach source-controller's artifacts; a Kustomization
applies what the pushed artifact holds and prunes what it drops; manual changes to what Flux
applied (a scale, a limit) are reverted."""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import ROOT, Smoke, wait_until

N = "flux-system"
HERE = os.path.dirname(os.path.abspath(__file__))
s = Smoke("platform/delivery/flux")


def ready_at(obj, rev=""):
    """Ready=True and the object's revision contains rev."""
    o = s.get("-n", N, obj).get("status", {})
    r = (o.get("artifact") or {}).get("revision", "") + o.get("lastAppliedRevision", "")
    return any(c["type"] == "Ready" and c["status"] == "True" for c in o.get("conditions", [])) and rev in r


def nudge(obj):
    s.k("-n", N, "annotate", "--overwrite", obj, f"reconcile.fluxcd.io/requestedAt={time.time_ns()}")


def wait_ready(obj, secs, rev=""):
    def ok():
        if ready_at(obj, rev):
            return True
        nudge(obj)
        return False
    return wait_until(ok, secs, step=5)


def push(*args):
    """e2e/push.sh: the tree (or without the fixture) as lab:e2e; returns the digest or ""."""
    p = subprocess.run([os.path.join(HERE, "e2e", "push.sh"), *args], capture_output=True, text=True)
    return p.stdout.strip().splitlines()[-1] if p.returncode == 0 and p.stdout.strip() else ""


# Only Flux reaches source-controller. The outside probe runs in lab-smoke, whose egress is open,
# so what blocks it is flux-system's ingress rule.
kc = s.probe(N, "smoke-flux-kc", {"app": "kustomize-controller"})
outside = s.probe(s.NODE_NS, "smoke-flux-outside")
s.ready(kc, outside)
SC = "source-controller.flux-system.svc.cluster.local."
s.denial("a pod outside flux-system can't reach source-controller", control=s.tcp(kc, SC, 80),
         blocked=not s.tcp(outside, SC, 80), control_why="a pod with kustomize-controller's labels can't either")

# Apply and prune from the artifact scripts/e2e.sh pushed.
reg = os.environ.get("E2E_REGISTRY", "127.0.0.1:5055")
rc, head = s.run(["curl", "-fsS", "--noproxy", "*", "-o", "/dev/null", "-D", "-", "-H",
                  "Accept: application/vnd.oci.image.manifest.v1+json", f"http://{reg}/v2/lab/manifests/e2e"])
digest = next((l.split(":", 1)[1].strip() for l in head.splitlines() if l.lower().startswith("docker-content-digest:")), "")
fixture = lambda: s.k("-n", N, "get", "configmap", "flux-fixture")[0] == 0
if not digest.startswith("sha256:"):
    s.bad("Kustomization lab-fixture applies the pushed artifact", f"registry {reg} has no lab:e2e")
elif not (wait_ready("ocirepository/lab", 90, "@" + digest) and wait_ready("kustomization/lab-fixture", 90, "@" + digest)
          and fixture()):
    s.bad("Kustomization lab-fixture applies the pushed artifact", "not Ready at " + digest)
else:
    s.ok("Kustomization lab-fixture applies the pushed artifact (ConfigMap flux-fixture)")
    d2 = push("--no-fixture")
    if not d2:
        s.bad("the fixture dropped from the artifact is pruned", "re-push failed")
    else:
        wait_ready("ocirepository/lab", 90, "@" + d2)
        nudge("kustomization/lab-fixture")
        gone = s.k("-n", N, "wait", "configmap/flux-fixture", "--for=delete", "--timeout=120s", timeout=150)[0] == 0
        s.check("the fixture dropped from the artifact is pruned", gone, "ConfigMap flux-fixture still there")
    d3 = push()  # restore, so a kept cluster starts from the tree as it is
    if not (d3 and wait_ready("kustomization/lab-fixture", 120, "@" + d3) and fixture()):
        s.bad("the fixture is back after re-pushing the tree")

# Drift: Flux reverts a scale of a Kustomization's Deployment and a hand-edited limit of a
# HelmRelease's. Needs web-search and observability in this run (nightly --all).
OP, OC = ("tools", "searxng"), ("observability", "otel-collector")
MEM = "/spec/template/spec/containers/0/resources/limits/memory"
reps = lambda: s.out("-n", OP[0], "get", "deployment", OP[1], "-o", "jsonpath={.spec.replicas}")
mem = lambda: s.out("-n", OC[0], "get", "deployment", OC[1], "-o",
                    "jsonpath={.spec.template.spec.containers[0].resources.limits.memory}")  # lint-ok: the drift Flux must revert
set_mem = lambda v: s.k("-n", OC[0], "patch", "deployment", OC[1], "--type=json",
                        "-p", json.dumps([{"op": "replace", "path": MEM, "value": v}]))
if s.k("-n", N, "get", "kustomization/web-search", "helmrelease/otel-collector")[0]:
    s.skip("Flux reverts drift", "web-search or observability isn't in this run")
else:
    # The fixture restore pushed a new revision: bring the dependency chain to it first, or each
    # link waits out Flux's 30 s dependency retry inside the 60 s budget below.
    rc, out = s.run(["bash", "-c", 'source "$1/scripts/lib/components.sh"; source "$1/scripts/lib/flux.sh"; '
                     'rev="$(flux_expected_rev)"; for c in $(resolve_order platform/tools/web-search platform/observability/observability); do '
                     'flux_managed "$c" || continue; flux_wait "$(flux_name "$c")" 300 "$rev" >/dev/null || '
                     '{ echo "$c not Ready at $rev"; exit 1; }; done', "bash", ROOT], timeout=1800)
    if rc:
        s.bad("setup: web-search, observability and their deps are Ready", out)
    want = mem() if wait_ready("helmrelease/otel-collector", 60) else ""

    def restore():
        if reps() != "1":
            s.k("-n", OP[0], "scale", "deployment", OP[1], "--replicas=1")
        if want and mem() != want:
            set_mem(want)
    s.on_exit(restore)
    s.k("-n", OP[0], "scale", "deployment", OP[1], "--replicas=0")
    nudge("kustomization/web-search")
    s.check("Flux reverts kubectl scale --replicas=0 of SearXNG within 60 s",
            wait_until(lambda: reps() == "1", 60), f"replicas={reps()}")
    if not want.endswith("i"):
        s.bad("Flux reverts a hand-edited memory limit of otel-collector", f"no limit while Ready: '{want}'")
    else:
        set_mem("192Mi" if want == "200Mi" else "200Mi")
        nudge("helmrelease/otel-collector")
        s.check(f"Flux reverts a hand-edited memory limit of otel-collector to {want} within 60 s",
                wait_until(lambda: mem() == want, 60), f"limit={mem()}")
    restore()
    for obj in ("kustomization/web-search", "helmrelease/otel-collector"):
        nudge(obj)
    for ns, dep in (OP, OC):
        s.k("-n", ns, "rollout", "status", "deployment", dep, "--timeout=120s", timeout=150)
    s.check("after the drift checks SearXNG and otel-collector are back and Ready",
            reps() == "1" and mem() == want and wait_ready("kustomization/web-search", 60)
            and wait_ready("helmrelease/otel-collector", 60), f"replicas={reps()} limit={mem()}")
s.done()
