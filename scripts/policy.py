#!/usr/bin/env python3
"""Lab policy for rendered manifests (stdin). See .claude/skills/k8s-component/SKILL.md.

Errors fail the check; warnings are printed for the reviewer. A component can exempt one
object from one rule in its `policy-exemptions` file: `<rule> <Kind>/<name>  # reason`
(the reason is required). Those files are guarded: the owner approves every exemption (ADR 0023).
"""
import argparse, sys, yaml

NAMESPACES = {"platform", "identity", "tools", "agents", "observability", "cert-manager", "flux-system", "lab-smoke"}
CLUSTER_SCOPED = {
    "Namespace", "ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition",
    "PriorityClass", "StorageClass", "PersistentVolume", "IngressClass", "RuntimeClass",
    "MutatingWebhookConfiguration", "ValidatingWebhookConfiguration", "APIService", "CSIDriver",
    "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding", "GatewayClass", "ClusterIssuer",
}
WORKLOADS = {"Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob"}
# RBAC that lets a ServiceAccount take over the cluster or read every Secret, and NetworkPolicies
# that open a namespace to anything (ADR 0023). Only the vm render: e2e fixtures never reach the VM.
ESCALATING_VERBS = {"escalate", "bind", "impersonate"}
WRITE_VERBS = {"create", "update", "patch", "delete", "deletecollection", "*"}
READ_VERBS = {"get", "list", "watch", "*"}
PUBLIC_CIDRS = {"0.0.0.0/0", "::/0"}
PUBLIC_EGRESS_PORTS = {"443", "https", "6443"}  # HTTPS out; the API server (no selector reaches it)


def builtin(group):
    """Kubernetes' own API groups ("" is core). A wildcard over an operator's CRD group is normal."""
    return "." not in group or group.endswith(".k8s.io")


def rbac_findings(obj):
    """Messages for dangerous grants in a (Cluster)Role, or a binding to cluster-admin."""
    kind, out = obj["kind"], []
    if kind in ("ClusterRoleBinding", "RoleBinding"):
        if (obj.get("roleRef") or {}).get("name") == "cluster-admin":
            out.append("binds cluster-admin")
        return out
    for r in obj.get("rules") or []:
        verbs, res, groups = set(r.get("verbs") or []), set(r.get("resources") or []), set(r.get("apiGroups") or [])
        core = any(builtin(g) for g in groups)
        if "*" in groups:
            out.append("apiGroups '*'")
        if core and "*" in verbs:
            out.append(f"verbs '*' on built-in groups {sorted(groups)}")
        if core and "*" in res and verbs & WRITE_VERBS:
            out.append(f"writes every resource of built-in groups {sorted(groups)}")
        if verbs & ESCALATING_VERBS:
            out.append(f"verbs {sorted(verbs & ESCALATING_VERBS)}")
        if (kind == "ClusterRole" and verbs & READ_VERBS
                and ("secrets" in res or ("*" in res and ("" in groups or "*" in groups)))):
            out.append("reads Secrets cluster-wide")
    return out


def netpol_findings(obj):
    """Messages for rules that admit every peer or the whole internet."""
    out = []
    for direction, peers in (("ingress", "from"), ("egress", "to")):
        for r in (obj.get("spec") or {}).get(direction) or []:
            if not r.get(peers):
                out.append(f"{direction} rule without '{peers}' allows every peer")
                continue
            if not any(((x.get("ipBlock") or {}).get("cidr")) in PUBLIC_CIDRS for x in r[peers]):
                continue
            ports = {str(pt.get("port")) for pt in r.get("ports") or []}
            if direction == "ingress":
                out.append("ingress from the whole internet (ipBlock 0.0.0.0/0)")
            elif not ports or ports - PUBLIC_EGRESS_PORTS:
                out.append(f"egress to the internet beyond :443 (ports {sorted(ports) or 'all'})")
    return out


def pod_spec(obj):
    spec = obj.get("spec") or {}
    if obj["kind"] == "Pod":
        return spec
    if obj["kind"] == "CronJob":
        return (((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec") or {}
    return (spec.get("template") or {}).get("spec") or {}


def load_exemptions(path):
    ex = set()
    try:
        lines = open(path).read().splitlines()
    except FileNotFoundError:
        return ex
    for n, line in enumerate(lines, 1):
        body, _, reason = line.partition("#")
        if not body.strip():
            continue
        parts = body.split()
        if len(parts) != 2 or not reason.strip():
            sys.exit(f"{path}:{n}: expected '<rule> <Kind>/<name>  # reason'")
        ex.add((parts[0], parts[1]))
    return ex


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--default-namespace", default="")
    ap.add_argument("--env", default="vm", choices=["vm", "e2e"])
    ap.add_argument("--exemptions", default="")
    a = ap.parse_args()
    exempt = load_exemptions(a.exemptions) if a.exemptions else set()
    errors, warnings = [], []
    vm_only = getattr(a, "env") == "vm"

    def report(level, rule, ref, msg):
        if (rule, ref) in exempt:
            return
        (errors if level == "error" else warnings).append(f"{level}: [{rule}] {ref}: {msg}")

    for obj in yaml.safe_load_all(sys.stdin):
        if not isinstance(obj, dict) or "kind" not in obj:
            continue
        kind, meta = obj["kind"], obj.get("metadata") or {}
        ref = f"{kind}/{meta.get('name', '?')}"

        if kind in CLUSTER_SCOPED:
            warnings.append(f"warning: [cluster-scoped] {ref}: say in the PR why it is cluster-wide")
            if kind == "Namespace" and meta.get("name") not in NAMESPACES:
                report("error", "namespace", ref, f"not one of {sorted(NAMESPACES)}")
        else:
            ns = meta.get("namespace") or a.default_namespace
            if ns not in NAMESPACES:
                report("error", "namespace", ref, f"namespace '{ns or 'unset'}' not one of {sorted(NAMESPACES)}")

        if kind == "Secret" and a.env == "vm" and (obj.get("data") or obj.get("stringData")):
            report("error", "secret", ref, "Secrets with values are created by the owner, not in Git (fake ones go in e2e/)")

        if vm_only and kind in ("ClusterRole", "Role", "ClusterRoleBinding", "RoleBinding"):
            for msg in rbac_findings(obj):
                report("error", "rbac", ref, f"{msg} (exempt it in policy-exemptions: owner-approved)")
        if vm_only and kind == "NetworkPolicy":
            for msg in netpol_findings(obj):
                report("error", "netpol", ref, f"{msg} (exempt it in policy-exemptions: owner-approved)")

        if kind not in WORKLOADS:
            continue
        spec = pod_spec(obj)
        pod_nonroot = (spec.get("securityContext") or {}).get("runAsNonRoot") is True
        for c in (spec.get("initContainers") or []) + (spec.get("containers") or []):
            cref = f"{ref} container {c.get('name', '?')}"
            res = c.get("resources") or {}
            missing = [f"{k}.{r}" for k in ("requests", "limits") for r in ("cpu", "memory")
                       if not (res.get(k) or {}).get(r)]
            if missing:
                report("error", "resources", ref, f"{cref}: missing {', '.join(missing)}")
            image = c.get("image", "")
            name_part = image.split("@")[0].rsplit("/", 1)[-1]
            if "@sha256:" not in image and (":" not in name_part or name_part.endswith(":latest")):
                report("error", "image-pin", ref, f"{cref}: image '{image}' needs an exact tag or digest")
            sc = c.get("securityContext") or {}
            if sc.get("allowPrivilegeEscalation") is not False or not (pod_nonroot or sc.get("runAsNonRoot") is True):
                report("warning", "security-context", ref, f"{cref}: set runAsNonRoot and allowPrivilegeEscalation: false")

    for line in errors + warnings:
        print(line)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
