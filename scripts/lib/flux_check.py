"""Static rules for Flux-managed components (k8s-component skill, "Flux").

usage: flux_check.py [<repo root>]   prints one `error:` line per broken rule, exit 1 if any.
Walks what Flux applies on the VM, from clusters/vm through every Kustomization path:
  - a component listed in clusters/vm/components has one top-level Kustomization named after it
    (infra/k3s -> infra-k3s, platform/x and platform/<slice>/x -> x) whose dependsOn equals its deps file;
  - no other Kustomization or HelmRelease has dependsOn (Flux can't depend across kinds, so the
    order lives on the top-level Kustomization only);
  - every Namespace, CRD and PersistentVolumeClaim carries kustomize.toolkit.fluxcd.io/prune:
    disabled (deleting one deletes the data);
  - the VM has no e2e objects: no object Flux applies there is also built by a listed
    component's e2e/ folder (stand-ins, fake Secrets, smoke helpers);
  - a component's chart OCIRepository has the url and tag of its chart pin (CHART, CHART_VERSION);
  - every <c>/flux folder is listed, and its e2e overlay changes only the source kind (plus
    spec.patches: chart mirrors, stand-in endpoints, the e2e issuer);
  - a component's top-level Kustomization has wait: true, or wait: false with explicit
    healthChecks (objects a controller creates at runtime are in no inventory);
  - postBuild substitution: for a Kustomization with postBuild, each object it applies,
    run through `flux envsubst --strict` with every ${var} it names set, equals the object with
    only those ${var} replaced. So no other `$` form ($$, a CEL or Helm ${…}) is mangled, and a
    literal one must be escaped as $${…}. Objects with substitute: disabled are skipped.
"""
import os
import pathlib
import re
import subprocess
import sys

import yaml

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
errors = []


def err(msg):
    errors.append(msg)


def build(path):
    r = subprocess.run(["kubectl", "kustomize", "--load-restrictor", "LoadRestrictionsNone", str(root / path)],
                       capture_output=True, text=True)
    if r.returncode:
        err(f"{path}: kustomize build failed: {r.stderr.strip().splitlines()[-1:]}")
        return []
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def flux_name(c):
    return c.replace("/", "-") if c.startswith("infra/") else c.rsplit("/", 1)[-1]


def deps_of(c):
    f = root / c / "deps"
    lines = f.read_text().splitlines() if f.exists() else []
    return sorted(flux_name(l.split("#")[0].strip()) for l in lines if l.split("#")[0].strip())


def chart_pin(c):
    f = root / c / "chart.env"
    if not f.exists():
        return None
    kv = dict(re.findall(r"^([A-Z_]+)=(.*)$", f.read_text(), re.M))
    return kv.get("CHART"), kv.get("CHART_VERSION")


listed = []
comp_file = root / "clusters/vm/components/kustomization.yaml"
for line in comp_file.read_text().splitlines():
    m = re.match(r"^\s*-\s*\.\./\.\./\.\./(.+?)/flux/?\s*$", line.split("#")[0])
    if m:
        listed.append(m.group(1))
top = {flux_name(c): c for c in listed}

# Walk: path -> objects, following each Flux Kustomization's spec.path.
seen, queue, substituted, vm_objs = set(), ["clusters/vm"], [], {}
while queue:
    path = queue.pop(0)
    if path in seen:
        continue
    seen.add(path)
    for o in build(path):
        kind, meta, spec = o.get("kind"), o.get("metadata", {}), o.get("spec", {}) or {}
        ref = f"{kind}/{meta.get('name')} (in {path})"
        vm_objs.setdefault((kind, meta.get("namespace"), meta.get("name")), ref)
        vm_objs.setdefault((kind, None, meta.get("name")), ref)  # e2e objects without a namespace
        if kind in ("Namespace", "CustomResourceDefinition", "PersistentVolumeClaim"):
            if (meta.get("annotations") or {}).get("kustomize.toolkit.fluxcd.io/prune") != "disabled":
                err(f"{ref}: Namespaces, CRDs and PVCs need the annotation kustomize.toolkit.fluxcd.io/prune: disabled")
        if kind == "Kustomization" and o.get("apiVersion", "").startswith("kustomize.toolkit.fluxcd.io/"):
            queue.append(spec.get("path", "").removeprefix("./").rstrip("/"))
            if spec.get("postBuild"):
                substituted.append((meta.get("name"), spec.get("path", "").removeprefix("./").rstrip("/")))
            if path == "clusters/vm/components" and meta.get("name") in top:
                if spec.get("wait") is not True and not (spec.get("wait") is False and spec.get("healthChecks")):
                    err(f"{ref}: needs wait: true, or wait: false with healthChecks")
        if kind in ("Kustomization", "HelmRelease") and "toolkit.fluxcd.io" in o.get("apiVersion", ""):
            got = sorted(d["name"] for d in spec.get("dependsOn", []))
            name = meta.get("name")
            if path == "clusters/vm/components" and name in top:
                want = deps_of(top[name])
                if got != want:
                    err(f"{ref}: dependsOn {got} must equal the deps of {top[name]}: {want}")
            elif got:
                err(f"{ref}: only a component's top-level Kustomization may have dependsOn (got {got})")
        if kind == "OCIRepository" and meta.get("name", "").endswith("-chart"):
            c = next((c for c in listed if path.startswith(c + "/")), None)
            pin = chart_pin(c) if c else None
            got = (spec.get("url"), (spec.get("ref") or {}).get("tag"))
            if pin is None or got != pin:
                err(f"{ref}: url/tag {got} must equal the chart pin of {c}: {pin}")

for c in listed:
    if (root / c / "e2e/kustomization.yaml").exists():
        for o in build(f"{c}/e2e"):
            m = o.get("metadata", {})
            hit = vm_objs.get((o.get("kind"), m.get("namespace"), m.get("name")))
            if hit:
                err(f"{hit}: is an e2e object of {c}/e2e; the VM must not apply it")

found = {o["metadata"]["name"] for p in ["clusters/vm/components"] for o in build(p)
         if o.get("kind") == "Kustomization"}
for name, c in top.items():
    if name not in found:
        err(f"{c}/flux: needs a Kustomization named {name} (the component's Flux name)")

for d in sorted(root.glob("*/**/flux/kustomization.yaml")):
    c = str(d.parent.parent.relative_to(root))
    if c.startswith("platform/delivery/flux") or "/e2e" in c:
        continue
    if c not in listed:
        err(f"{c}/flux exists but clusters/vm/components does not list ../../../{c}/flux")
        continue
    if not (d.parent / "e2e/kustomization.yaml").exists():
        continue
    base = {(o["kind"], o["metadata"]["name"]): o for o in build(f"{c}/flux")}
    for o in build(f"{c}/flux/e2e"):
        b = base.get((o["kind"], o["metadata"]["name"]))
        if b is None:
            err(f"{c}/flux/e2e: {o['kind']}/{o['metadata']['name']} is not in {c}/flux")
            continue
        s = dict(o.get("spec", {}))
        if o["kind"] == "Kustomization":
            if s.get("sourceRef") != {"kind": "OCIRepository", "name": "lab"}:
                err(f"{c}/flux/e2e: {o['metadata']['name']} must read OCIRepository lab")
            s["sourceRef"] = b["spec"].get("sourceRef")
            s.pop("patches", None)
            if "patches" in b["spec"]:
                s["patches"] = b["spec"]["patches"]
        if s != b.get("spec"):
            err(f"{c}/flux/e2e: {o['kind']}/{o['metadata']['name']} differs from {c}/flux beyond the source")

VAR = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
for name, path in substituted:
    for o in build(path):
        meta = o.get("metadata", {})
        marks = {**(meta.get("annotations") or {}), **(meta.get("labels") or {})}
        if marks.get("kustomize.toolkit.fluxcd.io/substitute") == "disabled":
            continue
        text = yaml.safe_dump(o, sort_keys=True)
        names = sorted(set(VAR.findall(text)))
        env = {"PATH": os.environ.get("PATH", "")} | {n: f"SUBST-{n}-SUBST" for n in names}
        r = subprocess.run(["flux", "envsubst", "--strict"], input=text, env=env, capture_output=True, text=True)
        # $${…} is the documented escape: it becomes a literal ${…}. Any other $$ is mangled.
        want = VAR.sub(lambda m, env=env: env[m.group(1)], text).replace("$${", "${")
        ref = f"{o.get('kind')}/{meta.get('name')} (Kustomization {name}, postBuild)"
        if r.returncode:
            err(f"{ref}: flux envsubst --strict failed: {r.stderr.strip()[-200:]}")
        elif r.stdout != want:
            # strict=False: a substitution may add or drop lines.
            diff = [f"{a.strip()!r} -> {b.strip()!r}" for a, b in zip(want.splitlines(), r.stdout.splitlines(), strict=False) if a != b]
            err(f"{ref}: substitution changes more than its ${{var}}s (escape literal $ forms as $${{…}}): {diff[:3]}")

for e in errors:
    print(f"error: {e}")
sys.exit(1 if errors else 0)
