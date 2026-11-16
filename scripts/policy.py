#!/usr/bin/env python3
"""Lab policy for rendered manifests (stdin). See .claude/skills/k8s-component/SKILL.md.

Errors fail the check; warnings are printed for the reviewer. A component can exempt one
object from one rule in its `policy-exemptions` file: `<rule> <Kind>/<name>  # reason`
(the reason is required).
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
            warnings.append(f"warning: [cluster-scoped] {ref}: needs-human if the deploy identity needs new rights")
            if kind == "Namespace" and meta.get("name") not in NAMESPACES:
                report("error", "namespace", ref, f"not one of {sorted(NAMESPACES)}")
        else:
            ns = meta.get("namespace") or a.default_namespace
            if ns not in NAMESPACES:
                report("error", "namespace", ref, f"namespace '{ns or 'unset'}' not one of {sorted(NAMESPACES)}")

        if kind == "Secret" and a.env == "vm" and (obj.get("data") or obj.get("stringData")):
            report("error", "secret", ref, "Secrets with values are created by the owner, not in Git (fake ones go in e2e/)")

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
