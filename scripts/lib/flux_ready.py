"""Live checks of a Flux-managed component (#138), after flux_ready saw its Kustomization Ready.

usage: flux_ready.py <component> <kustomization name>   (env KUBE_CONTEXT)
Prints `ok`/`FAIL` lines; exit 1 if any failed. Reads the Kustomization's inventory, so it checks
exactly the objects Flux applied:
  AC1/AC2  dependsOn = the component's deps, wait: true (or wait: false + healthChecks, #139);
  AC2      CRDs Established, quotas have a status, HelmReleases Ready on their current spec;
  AC3      Namespaces, CRDs and PVCs (#141 AC7) carry kustomize.toolkit.fluxcd.io/prune: disabled;
  AC4      HelmReleases: one Helm release of that name, in its own namespace, rollback, drift;
  AC7      no object keeps a lab-* field manager (install.sh's) next to kustomize-controller.
"""
import json
import os
import pathlib
import subprocess
import sys

comp, name = sys.argv[1].rstrip("/"), sys.argv[2]
ctx = os.environ["KUBE_CONTEXT"]
root = pathlib.Path(__file__).resolve().parents[2]
failed = False


def ok(msg):
    print(f"ok #138 {msg}")


def bad(msg):
    global failed
    failed = True
    print(f"FAIL #138 {msg}")


def kubectl(*args):
    r = subprocess.run(["kubectl", "--context", ctx, *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "kubectl failed")
    return json.loads(r.stdout)


def flux_name(c):
    c = c.removeprefix("platform/")
    return c.replace("/", "-")


def cond(obj, kind):
    return next((c["status"] for c in obj.get("status", {}).get("conditions", []) if c["type"] == kind), None)


ks = kubectl("-n", "flux-system", "get", "kustomization", name, "-o", "json")
deps_file = root / comp / "deps"
deps = []
if deps_file.exists():
    deps = [l.split("#")[0].strip() for l in deps_file.read_text().splitlines()]
want = sorted(flux_name(d) for d in deps if d)
got = sorted(d["name"] for d in ks["spec"].get("dependsOn", []))
# wait: true, or (#139) wait: false with explicit healthChecks for objects in no inventory.
hcs = ks["spec"].get("healthChecks") or []
waits = ks["spec"].get("wait") is True or (ks["spec"].get("wait") is False and hcs)
how = "wait: true" if ks["spec"].get("wait") else f"{len(hcs)} healthChecks"
if got == want and waits:
    ok(f"AC1 Kustomization {name}: dependsOn {got} = deps, {how}")
else:
    bad(f"AC1 Kustomization {name}: dependsOn {got} = deps {want}, wait: true or healthChecks: "
        f"wait={ks['spec'].get('wait')} healthChecks={len(hcs)}")

# Inventory ids: <namespace>_<name>_<group>_<Kind>.
by_ns = {}
for e in ks.get("status", {}).get("inventory", {}).get("entries", []):
    ns, n, group, kind = e["id"].split("_")  # Kubernetes names and groups have no "_"
    res = f"{kind}.{e['v']}.{group}" if group else kind
    by_ns.setdefault(ns, []).append(f"{res}/{n}")
objs = []
for ns, refs in sorted(by_ns.items()):
    try:
        out = kubectl(*(["-n", ns] if ns else []), "get", *refs, "-o", "json")
    except RuntimeError as e:
        bad(f"AC6 inventory of {name} readable ({ns or 'cluster'}): {e}")
        continue
    objs += out["items"] if out.get("kind") == "List" else [out]
if not objs:
    bad(f"AC6 Kustomization {name} has an inventory")

notready, unannotated, managers, quotas, crds = [], [], [], 0, 0
for o in objs:
    kind, meta = o["kind"], o["metadata"]
    ref = f"{kind}/{meta.get('namespace', '') + '/' if meta.get('namespace') else ''}{meta['name']}"
    if kind in ("Namespace", "CustomResourceDefinition", "PersistentVolumeClaim"):
        if meta.get("annotations", {}).get("kustomize.toolkit.fluxcd.io/prune") != "disabled":
            unannotated.append(ref)
    if kind == "CustomResourceDefinition":
        crds += 1
        if cond(o, "Established") != "True":
            notready.append(ref)
    if kind == "ResourceQuota":
        quotas += 1
        if not o.get("status", {}).get("hard"):
            notready.append(ref)
    for m in meta.get("managedFields", []):
        if m.get("manager", "").startswith("lab-") and m.get("operation") == "Apply":
            managers.append(f"{ref}={m['manager']}")

hrs = [o for o in objs if o["kind"] == "HelmRelease"]
for hr in hrs:
    st = hr.get("status", {})
    if cond(hr, "Ready") != "True" or st.get("observedGeneration") != hr["metadata"]["generation"]:
        notready.append(f"HelmRelease/{hr['metadata']['name']}")
if notready:
    bad(f"AC2 {name}: everything it waits for is ready: not ready: {' '.join(notready)}")
else:
    ok(f"AC2 {name}: {crds} CRDs Established, {quotas} quotas with status, {len(hrs)} HelmReleases Ready")
if unannotated:
    bad(f"AC3 {name}: Namespaces, CRDs and PVCs carry prune: disabled: missing on {' '.join(unannotated)}")
else:
    ok(f"AC3 {name}: every Namespace, CRD and PVC it applies carries prune: disabled")
if managers:
    bad(f"AC7 {name}: no lab-* field manager left: {' '.join(managers)}")
else:
    ok(f"AC7 {name}: {len(objs)} objects, no lab-* field manager left (kustomize-controller owns them)")

def secrets_listable():
    """Helm keeps releases in Secrets; the VM verify identity lab-smoke can't list them (#142)."""
    r = subprocess.run(["kubectl", "--context", ctx, "auth", "can-i", "list", "secrets", "-A"],
                       capture_output=True, text=True)
    return r.stdout.strip() == "yes"


helm_readable = secrets_listable() if hrs else True
for hr in hrs:
    s, n = hr["spec"], hr["metadata"]["name"]
    rel, ns = s.get("releaseName"), s.get("targetNamespace")
    if helm_readable:
        r = subprocess.run(["helm", "--kube-context", ctx, "list", "-A", "-f", f"^{rel}$", "-o", "json"],
                           capture_output=True, text=True)
        where = [(x["namespace"], x["status"]) for x in json.loads(r.stdout)] if r.returncode == 0 else r.stderr.strip()
    else:  # helm-controller's record of the latest release (it can't show a stray second one)
        last = (hr.get("status", {}).get("history") or [{}])[0]
        where = [(last.get("namespace"), last.get("status"))] if last.get("name") == rel else [("?", f"history: {last}")]
    spec_ok = (s.get("storageNamespace") == ns and
               s.get("upgrade", {}).get("remediation", {}).get("strategy") == "rollback" and
               s.get("driftDetection", {}).get("mode") == "enabled")
    if spec_ok and where == [(ns, "deployed")]:
        how = "" if helm_readable else " (from HelmRelease status: this identity can't read Helm's release Secrets)"
        ok(f"AC4 HelmRelease {n}: one Helm release {rel} in {ns}, deployed; upgrade rollback, drift detection on{how}")
    else:
        bad(f"AC4 HelmRelease {n}: one release {rel} in {ns} with rollback and drift: releases {where} "
            f"storage={s.get('storageNamespace')} upgrade={s.get('upgrade')} drift={s.get('driftDetection')}")

sys.exit(1 if failed else 0)
