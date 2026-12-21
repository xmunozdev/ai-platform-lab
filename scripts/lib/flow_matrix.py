#!/usr/bin/env python3
"""Who can reach whom on the VM, computed from the rendered NetworkPolicies, must equal docs/flows.yaml.

Usage: flow_matrix.py <render-dir> <flows.yaml> [--print]. <render-dir> holds one `<component with / as __>.yaml`
per component (written by check.sh). Prints one `error:` line per difference and exits 1; --print writes the
computed flows as YAML instead, to paste into the file once each new one is meant.

A flow is `source pod -> target pod : port`, open when the source's egress and the target's ingress both allow it
(a side no policy isolates allows everything). Pods come from the rendered workloads plus the file's `pods`: the ones
a controller creates, and one stand-in per client label. `<ns>/*` is a pod without labels: what every pod of the
namespace may do, so it isn't repeated per pod. A flow every pod of a `groups` component has is listed once, under
the group's name. Outside the cluster: `internet` (no private ranges), `any-ip` and `node` (the VM itself).
An allow that opens no flow is an error too: its other half is missing, or it names an unknown pod.
"""
import ipaddress
import pathlib
import re
import sys

import yaml

POD_NET = ipaddress.ip_network("10.42.0.0/16")
PRIVATE = {"0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16"}
NODE = "10.42.0.1/32"  # the pod bridge: kubelet probes, the API server's webhook calls, NodePorts
WORKLOADS = {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"}
SIDES = {"Ingress": ("ingress", "from"), "Egress": ("egress", "to")}
ALL = "*"


def matches(selector, labels):
    for k, v in (selector.get("matchLabels") or {}).items():
        if labels.get(k) != v:
            return False
    for e in selector.get("matchExpressions") or []:
        k, op, values = e["key"], e["operator"], e.get("values") or []
        if op not in ("In", "NotIn", "Exists", "DoesNotExist"):
            raise ValueError(f"unknown selector operator {op}")
        if (op == "In" and labels.get(k) not in values or op == "NotIn" and labels.get(k) in values
                or op == "Exists" and k not in labels or op == "DoesNotExist" and k in labels):
            return False
    return True


def cidr_name(block):
    cidr, but = block["cidr"], set(block.get("except") or [])
    if cidr == NODE:
        return "node"
    if cidr == "0.0.0.0/0" and not but:
        return "any-ip"
    if cidr == "0.0.0.0/0" and but == PRIVATE:
        return "internet"
    return cidr + (f" except {', '.join(sorted(but))}" if but else "")


def covers_pods(block):
    """The range holds pod addresses, so it also admits pods that no selector names."""
    net = ipaddress.ip_network(block["cidr"])
    return (block["cidr"] != NODE and net.version == 4 and net.overlaps(POD_NET)
            and not any(POD_NET.subnet_of(ipaddress.ip_network(x)) for x in block.get("except") or []))


def port_of(p, ref):
    if "endPort" in p or not isinstance(p.get("port"), (int, type(None))):
        raise ValueError(f"{ref}: name each port by its number (no names, no endPort)")
    proto = p.get("protocol", "TCP")
    port = p.get("port", ALL)
    return port if proto == "TCP" else f"{port}/{proto}"


class Allow:
    """One peer of one rule: `block` or a pair of selectors; no peer at all is every address."""

    def __init__(self, ref, ns, side, peer, ports):
        self.ref, self.ns, self.side, self.ports, self.used = ref, ns, side, ports, False
        self.block = peer.get("ipBlock") if peer else {"cidr": "0.0.0.0/0"}
        self.peer = peer

    def admits(self, pod):
        if self.block:
            return covers_pods(self.block)
        ns_sel = self.peer.get("namespaceSelector")
        in_ns = pod.ns == self.ns if ns_sel is None else matches(ns_sel, {"kubernetes.io/metadata.name": pod.ns})
        return in_ns and matches(self.peer.get("podSelector") or {}, pod.labels)

    def __str__(self):
        ports = ", ".join(map(str, self.ports))
        return f"{self.ref}: {self.side.lower()} {yaml.safe_dump(self.peer, default_flow_style=True, width=999).strip()} : {ports}"


OPEN = Allow("no policy", "", "", None, [ALL])


class Pod:
    def __init__(self, name, labels, component=None):
        self.name, self.ns, self.labels, self.component = name, name.split("/")[0], labels, component
        self.allows = {}  # side -> its allows; a side no policy isolates: [OPEN]


def both(a, b):
    """The ports two lists share, `*` being all of them."""
    return set(b) if ALL in a else set(a) if ALL in b else set(a) & set(b)


def default_namespace(component):
    """As check.sh: the chart's, else the kustomization's."""
    for f, rx in (("chart.env", r"^NAMESPACE=(.+)$"), ("manifests/kustomization.yaml", r"^namespace:\s*(\S+)")):
        p = pathlib.Path(component, f)
        if p.exists() and (m := re.search(rx, p.read_text(), re.M)):
            return m[1]
    return None


def load(render_dir, declared):
    pods, policies = {}, []
    for f in sorted(pathlib.Path(render_dir).glob("*.yaml")):
        component = f.stem.replace("__", "/")
        for o in yaml.safe_load_all(f.read_text()):
            if not isinstance(o, dict) or o.get("kind") not in WORKLOADS | {"NetworkPolicy", "Pod"}:
                continue
            ns = o["metadata"].get("namespace") or default_namespace(component)
            name, spec = f"{ns}/{o['metadata']['name']}", o.get("spec") or {}
            if o["kind"] == "NetworkPolicy":
                policies.append((ns, name, spec))
                continue
            holder = spec["jobTemplate"]["spec"] if o["kind"] == "CronJob" else spec
            meta = o["metadata"] if o["kind"] == "Pod" else holder["template"].get("metadata") or {}
            pods[name] = Pod(name, meta.get("labels") or {}, component)
    for name, labels in declared.items():
        if name in pods:
            raise ValueError(f"{name}: declared under pods, but it is rendered")
        pods[name] = Pod(name, labels or {})
    for ns in {ns for ns, _, _ in policies}:
        pods[f"{ns}/*"] = Pod(f"{ns}/*", {})
    return pods, policies


def compute(render_dir, declared, groups):
    """({(source, target, port)}, [problem])"""
    pods, policies = load(render_dir, declared)
    allows, problems = [], []
    for ns, name, spec in policies:
        selected = [p for p in pods.values() if p.ns == ns and matches(spec.get("podSelector") or {}, p.labels)]
        if not selected:
            problems.append(f"NetworkPolicy {name} selects no known pod (a controller's pod goes under `pods`)")
        for side in spec.get("policyTypes") or ["Ingress"] + ["Egress"] * ("egress" in spec):
            rules_key, peers_key = SIDES[side]
            mine = [Allow(f"NetworkPolicy {name}", ns, side, peer, [port_of(p, name) for p in rule.get("ports") or [{}]])
                    for rule in spec.get(rules_key) or [] for peer in rule.get(peers_key) or [None]]
            allows += mine
            for p in selected:
                p.allows.setdefault(side, []).extend(mine)

    def side_of(pod, side):
        return pod.allows.get(side, [OPEN])

    flows = set()
    for p in pods.values():  # with addresses outside the cluster
        for side in SIDES:
            for a in side_of(p, side):
                if a.block:
                    a.used = True
                    pair = (p.name, cidr_name(a.block)) if side == "Egress" else (cidr_name(a.block), p.name)
                    flows |= {(*pair, port) for port in a.ports}
    for s in pods.values():
        for t in pods.values():
            for out in side_of(s, "Egress"):
                if not out.admits(t):
                    continue
                for into in side_of(t, "Ingress"):
                    # Two address ranges name neither pod: the any-ip lines above already say it.
                    if (out.block and into.block) or not into.admits(s):
                        continue
                    if ports := both(out.ports, into.ports):
                        out.used = into.used = True
                        flows |= {(s.name, t.name, port) for port in ports}
    problems += sorted({f"{a} opens nothing: the other side doesn't allow it, or no known pod matches"
                        for a in allows if not a.used})

    # Say once what every pod of a namespace, then every pod of a group, may do.
    star = lambda n: f"{pods[n].ns}/*" if n in pods else n
    flows = {(s, t, port) for s, t, port in flows
             if not any((a, b, port) in flows and (a, b) != (s, t) for a in {s, star(s)} for b in {t, star(t)})}
    for group, component in groups.items():
        members = {p.name for p in pods.values() if p.component == component and p.ns == group.split("/")[0]}
        if not members:
            problems.append(f"group {group}: {component} renders no pod in {group.split('/')[0]}")
        for i in (0, 1):
            put = lambda f, n: (*f[:i], n, *f[i + 1:])
            shared = {f for f in flows if f[i] in members and all(put(f, m) in flows for m in members)}
            flows = flows - shared | {put(f, group) for f in shared}
    return flows, problems


def as_tree(flows):
    """target -> port -> sources, sorted: the shape of the file's `flows`."""
    tree = {}
    for s, t, port in sorted(flows, key=lambda f: (f[1], str(f[2]).zfill(9), f[0])):
        tree.setdefault(t, {}).setdefault(port, []).append(s)
    return tree


def main(render_dir, doc, *opts):
    want = yaml.safe_load(pathlib.Path(doc).read_text()) or {}
    try:
        got, problems = compute(render_dir, want.get("pods") or {}, want.get("groups") or {})
    except ValueError as e:
        print(f"error: {e}")
        return 1
    if "--print" in opts:
        print(yaml.safe_dump({"flows": as_tree(got)}, sort_keys=False, default_flow_style=None, width=110), end="")
        return 0
    listed = {(s, t, port) for t, ports in (want.get("flows") or {}).items() for port, ss in ports.items() for s in ss}
    problems += [f"{s} -> {t} : {port} is allowed but not in {doc}" for s, t, port in sorted(got - listed, key=str)]
    problems += [f"{s} -> {t} : {port} is in {doc} but no policy allows it" for s, t, port in sorted(listed - got, key=str)]
    for p in problems:
        print(f"error: {p}")
    if not problems:
        print(f"{len(got)} flows, all in {doc}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
