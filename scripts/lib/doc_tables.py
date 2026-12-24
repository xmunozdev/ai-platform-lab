#!/usr/bin/env python3
"""Regenerate the Versions and Resources tables in docs/architecture.md from the vm renders.

Usage: doc_tables.py <render-dir> <doc>. <render-dir> holds one `<component with / as __>.yaml`
per component (written by check.sh). Rewrites the blocks between
`<!-- generated:<name> -->` and `<!-- /generated -->`; exits 1 if the doc changed, so CI fails
on stale tables and a local check.sh run fixes them.
"""
import pathlib, re, sys, yaml

WORKLOADS = {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"}


def mib(q):
    if not q:
        return 0
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(Ki|Mi|Gi|K|M|G)?", str(q))
    if not m:
        return 0
    n, u = float(m.group(1)), m.group(2) or ""
    return n * {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024, "K": 1e3 / 2**20, "M": 1e6 / 2**20, "G": 1e9 / 2**20, "": 1 / 2**20}[u]


def pod_spec(o):
    s = o.get("spec") or {}
    if o["kind"] == "AgentgatewayParameters":  # the controller deploys the proxy from these
        return {"containers": [{"name": "proxy", "image": "",
                                "resources": s.get("resources") or {}}]}
    if o["kind"] in WORKLOADS:
        if s.get("replicas") == 0:  # scaled to zero: no pod (e.g. a chart part with no off switch)
            return None
        if o["kind"] == "CronJob":
            s = (s.get("jobTemplate") or {}).get("spec") or {}
        return ((s.get("template") or {}).get("spec")) or {}
    return None


def scan(path):
    images, rows = set(), []
    for o in yaml.safe_load_all(path.read_text()):
        if not isinstance(o, dict) or "kind" not in o:
            continue
        ps = pod_spec(o)
        if ps is None:
            continue
        cs = (ps.get("initContainers") or []) + (ps.get("containers") or [])
        for c in cs:
            name = o["metadata"]["name"] if len(cs) == 1 else f"{o['metadata']['name']}/{c['name']}"
            if c.get("image"):
                images.add(c["image"].split("@")[0])
            r = c.get("resources") or {}
            req, lim = (r.get("requests") or {}).get("memory"), (r.get("limits") or {}).get("memory")
            rows.append((name, req, lim, o["kind"] in ("Job", "CronJob")))
    return images, rows


def fmt(mi):
    return f"{mi / 1024:.2f} GiB" if mi >= 1024 else f"{mi:.0f} MiB"


def chart(comp):
    env = pathlib.Path(comp, "chart.env")
    if not env.exists():
        return "–"
    kv = dict(l.split("=", 1) for l in env.read_text().splitlines() if "=" in l and not l.startswith("#"))
    return f"`{kv['CHART'].rsplit('/', 1)[-1]}` {kv['CHART_VERSION']}"


def main(render_dir, doc):
    versions = ["| Component | Chart | Images |", "|---|---|---|"]
    k3s = re.search(r'^K3S_VERSION="([^"]+)"', pathlib.Path("deploy/bootstrap-vm.sh").read_text(), re.M)
    versions.append(f"| k3s | – | {k3s.group(1) if k3s else '?'} |")
    budget = ["| Component | Containers (memory request / limit) | Limits total |", "|---|---|---|"]
    total = 0.0
    for f in sorted(pathlib.Path(render_dir).glob("*.yaml")):
        comp = f.stem.replace("__", "/")
        images, rows = scan(f)
        if images or chart(comp) != "–":
            versions.append(f"| {comp} | {chart(comp)} | {', '.join(f'`{i}`' for i in sorted(images)) or '–'} |")
        if rows:
            lim = sum(mib(l) for _, _, l, job in rows if not job)
            total += lim
            cells = ", ".join(f"{n} {r or '?'}/{l or '?'}" + (" (Job)" if job else "") for n, r, l, job in rows)
            budget.append(f"| {comp} | {cells} | {fmt(lim)} |")
    budget.append(f"| **All** (excl. Jobs) | | **{fmt(total)}** |")

    p = pathlib.Path(doc)
    old = p.read_text()
    new = old
    for name, body in (("versions", versions), ("resources", budget)):
        pat = re.compile(rf"(<!-- generated:{name} -->\n).*?(<!-- /generated -->)", re.S)
        if not pat.search(new):
            sys.exit(f"{doc}: no <!-- generated:{name} --> block")
        new = pat.sub(lambda m, body=body: m.group(1) + "\n".join(body) + "\n" + m.group(2), new)
    if new != old:
        p.write_text(new)
        print(f"{doc}: generated tables were stale; rewrote them, commit the change")
        return 1
    print("up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
