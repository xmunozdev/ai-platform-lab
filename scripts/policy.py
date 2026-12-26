#!/usr/bin/env python3
"""Lab policy for rendered manifests (stdin). See .claude/skills/k8s-component/SKILL.md.

Errors fail the check; warnings are printed for the reviewer. A component can exempt one
object from one rule in its `policy-exemptions` file: `<rule> <Kind>/<name>  # reason`
(the reason is required). Those files are guarded: the owner approves every exemption (ADR 0023).
"""
import argparse, json, sys, yaml

NAMESPACES = {"platform", "identity", "tools", "agents", "observability", "portal", "data", "cert-manager", "flux-system", "lab-smoke"}
CLUSTER_SCOPED = {
    "Namespace", "ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition",
    "PriorityClass", "StorageClass", "PersistentVolume", "IngressClass", "RuntimeClass",
    "MutatingWebhookConfiguration", "ValidatingWebhookConfiguration", "APIService", "CSIDriver",
    "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding", "GatewayClass", "ClusterIssuer",
}
WORKLOADS = {"Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob"}
# Rules that stand in for the owner's review of infra (ADR 0023). Only the vm render: e2e fixtures
# never reach the VM. An owner-approved policy-exemptions line is the only way past one.
ESCALATING_VERBS = {"escalate", "bind", "impersonate"}
WRITE_VERBS = {"create", "update", "patch", "delete", "deletecollection", "*"}
READ_VERBS = {"get", "list", "watch", "*"}
ADMISSION = {"MutatingWebhookConfiguration", "ValidatingWebhookConfiguration", "ValidatingAdmissionPolicy",
             "ValidatingAdmissionPolicyBinding", "MutatingAdmissionPolicy", "MutatingAdmissionPolicyBinding"}
# (resource, verbs) pairs that hand out a token, a shell, the node or the admission chain.
ESCALATING_GRANTS = [
    ({"serviceaccounts/token"}, {"create", "*"}), ({"pods/exec", "pods/attach"}, {"create", "get", "*"}),
    ({"nodes/proxy"}, READ_VERBS | WRITE_VERBS), ({"certificatesigningrequests/approval"}, {"update", "patch", "*"}),
    ({"mutatingwebhookconfigurations", "validatingwebhookconfigurations", "validatingadmissionpolicies",
      "validatingadmissionpolicybindings", "mutatingadmissionpolicies", "mutatingadmissionpolicybindings"},
     WRITE_VERBS),
]
SAFE_CLUSTER_ROLES = {"view"}  # built-in roles a binding may use without defining them
PSA_OK = {"baseline", "restricted"}
PUBLIC_PREFIX = 8  # an ipBlock wider than /8 counts as the internet
PUBLIC_EGRESS_PORTS = {"443", "https", "6443"}  # HTTPS out; the API server (no selector reaches it)
PAID_RISK_PROVIDERS = {"Openrouter"}  # pay-per-token unless the model ID ends in :free
OWNER_REALM = "lab-admin"  # the owner's admin login (ADR 0016): every user enrols TOTP


def builtin(group):
    """Kubernetes' own API groups ("" is core). A wildcard over an operator's CRD group is normal."""
    return "." not in group or group.endswith(".k8s.io")


def rbac_findings(obj, ns, local_roles):
    """Messages for grants that take over the cluster, a namespace's Secrets or the admission chain."""
    kind, out = obj["kind"], []
    if kind in ("ClusterRoleBinding", "RoleBinding"):
        ref = obj.get("roleRef") or {}
        if ref.get("name") == "cluster-admin":
            out.append("binds cluster-admin")
        elif ref.get("kind") == "ClusterRole" and ref.get("name") not in local_roles | SAFE_CLUSTER_ROLES:
            out.append(f"binds ClusterRole {ref.get('name')} that this component doesn't define")
        return out
    if obj.get("aggregationRule"):
        out.append("aggregationRule (inherits rules from other roles)")
    wide = kind == "ClusterRole" or ns == "flux-system"  # Flux's Git credentials live in flux-system
    for r in obj.get("rules") or []:
        verbs, res, groups = set(r.get("verbs") or []), set(r.get("resources") or []), set(r.get("apiGroups") or [])
        core = any(builtin(g) for g in groups)
        if "*" in groups:
            out.append("apiGroups '*'")
        elif core and "*" in verbs:
            out.append(f"verbs '*' on built-in groups {sorted(groups)}")
        elif core and "*" in res and verbs & WRITE_VERBS:
            out.append(f"writes every resource of built-in groups {sorted(groups)}")
        if verbs & ESCALATING_VERBS:
            out.append(f"verbs {sorted(verbs & ESCALATING_VERBS)}")
        if wide and verbs & READ_VERBS and ("secrets" in res or ("*" in res and ("" in groups or "*" in groups))):
            out.append("reads Secrets cluster-wide" if kind == "ClusterRole" else "reads Secrets in flux-system")
        if kind == "ClusterRole" and "pods" in res and "" in groups and verbs & {"create", "*"}:
            out.append("creates pods in every namespace")
        for names, bad in ESCALATING_GRANTS:
            if res & names and verbs & bad:
                out.append(f"{sorted(verbs & bad)} on {sorted(res & names)}")
    return out


def internet(peer):
    cidr = (peer.get("ipBlock") or {}).get("cidr", "")
    return "/" in cidr and int(cidr.rsplit("/", 1)[1]) < PUBLIC_PREFIX


def netpol_findings(obj):
    """Messages for rules that admit every peer, every namespace or the internet."""
    out = []
    for direction, peers in (("ingress", "from"), ("egress", "to")):
        for r in (obj.get("spec") or {}).get(direction) or []:
            if not r.get(peers):
                out.append(f"{direction} rule without '{peers}' allows every peer")
                continue
            if any(x.get("namespaceSelector") == {} and not x.get("podSelector") for x in r[peers]):
                out.append(f"{direction} to every pod of every namespace (namespaceSelector: {{}})")
            if not any(internet(x) for x in r[peers]):
                continue
            ports = r.get("ports") or []
            if direction == "ingress":
                out.append("ingress from the internet (ipBlock wider than /8)")
            elif not ports or any("endPort" in pt or str(pt.get("port")) not in PUBLIC_EGRESS_PORTS for pt in ports):
                out.append(f"egress to the internet beyond :443 (ports {ports or 'all'})")
    return out


def workload_findings(spec, ns, local_sas):
    """Messages for pods that reach the node or borrow another component's identity."""
    out = []
    for k in ("hostNetwork", "hostPID", "hostIPC"):
        if spec.get(k):
            out.append(f"{k}: true")
    out += [f"hostPath volume {v.get('name')}" for v in spec.get("volumes") or [] if "hostPath" in v]
    for c in (spec.get("initContainers") or []) + (spec.get("containers") or []):
        if (c.get("securityContext") or {}).get("privileged"):
            out.append(f"container {c.get('name')} is privileged")
    sa = spec.get("serviceAccountName") or spec.get("serviceAccount") or "default"
    if sa != "default" and sa not in local_sas:
        out.append(f"runs as ServiceAccount {sa} that this component doesn't define")
    if ns == "flux-system":
        out.append("runs in flux-system (Flux's controllers are cluster-admin)")
    return out


def model_findings(objs):
    """(ref, message) for Openrouter models that could cost money or take traffic before a free tier."""
    models = {(o.get("metadata") or {}).get("name"): o.get("spec") or {} for o in objs if o["kind"] == "AgentgatewayModel"}
    out = []
    for name, s in models.items():
        ref = f"AgentgatewayModel/{name}"
        if s.get("provider") in PAID_RISK_PROVIDERS and not str((s.get("match") or {}).get("model", "")).endswith(":free"):
            out.append((ref, f"{s['provider']} model '{(s.get('match') or {}).get('model')}' is not a ':free' one"))
        targets = ((s.get("virtualModel") or {}).get("failover") or {}).get("targets") or []
        prios = [t.get("priority", 0) for t in targets]
        for t in targets:
            target = (t.get("modelRef") or {}).get("name")
            p = t.get("priority", 0)
            if (models.get(target) or {}).get("provider") in PAID_RISK_PROVIDERS and (p != max(prios) or prios.count(p) > 1):
                out.append((ref, f"failover target {target} must be alone in the last priority (quota of last resort)"))
    return out


def realm_findings(obj):
    """Messages for Keycloak realm files (ConfigMap data *.json) that let strangers in."""
    out = []
    for key, val in (obj.get("data") or {}).items():
        try:
            r = json.loads(val) if key.endswith(".json") else None
        except ValueError:
            continue
        if not isinstance(r, dict) or "realm" not in r:
            continue
        if r.get("registrationAllowed") is not False:
            out.append(f"{key}: realm {r['realm']} needs registrationAllowed: false")
        if r.get("bruteForceProtected") is not True:
            out.append(f"{key}: realm {r['realm']} needs bruteForceProtected: true")
        totp = any(a.get("alias") == "CONFIGURE_TOTP" and a.get("enabled") and a.get("defaultAction")
                   for a in r.get("requiredActions") or [])
        if r["realm"] == OWNER_REALM and not totp:
            out.append(f"{key}: realm {OWNER_REALM} needs CONFIGURE_TOTP as an enabled default required action")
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
    ap.add_argument("--inventory", default="", help="append one `Kind namespace name` line per object")
    a = ap.parse_args()
    exempt = load_exemptions(a.exemptions) if a.exemptions else set()
    errors, warnings = [], []
    vm_only = a.env == "vm"
    objs = [o for o in yaml.safe_load_all(sys.stdin) if isinstance(o, dict) and "kind" in o]
    local_roles = {(o.get("metadata") or {}).get("name") for o in objs if o["kind"] == "ClusterRole"}
    local_sas = {(o.get("metadata") or {}).get("name") for o in objs if o["kind"] == "ServiceAccount"}
    deny = {(o.get("metadata") or {}).get("namespace") for o in objs if o["kind"] == "NetworkPolicy"
            and (o.get("metadata") or {}).get("name") == "default-deny"
            and (o.get("spec") or {}).get("podSelector") == {}
            and set((o.get("spec") or {}).get("policyTypes") or []) == {"Ingress", "Egress"}}

    def report(level, rule, ref, msg):
        if (rule, ref) in exempt:
            return
        (errors if level == "error" else warnings).append(f"{level}: [{rule}] {ref}: {msg}")

    if a.inventory:  # check.sh fails when two components define the same object (ADR 0023)
        with open(a.inventory, "a") as f:
            for o in objs:
                m = o.get("metadata") or {}
                n = "-" if o["kind"] in CLUSTER_SCOPED else m.get("namespace") or a.default_namespace or "?"
                f.write(f"{o['kind']} {n} {m.get('name', '?')}\n")
    for ref, msg in model_findings(objs):
        report("error", "model-cost", ref, msg)
    for obj in objs:
        kind, meta = obj["kind"], obj.get("metadata") or {}
        ref = f"{kind}/{meta.get('name', '?')}"
        if kind == "ConfigMap":
            for msg in realm_findings(obj):
                report("error", "realm", ref, msg)

        if kind in CLUSTER_SCOPED:
            warnings.append(f"warning: [cluster-scoped] {ref}: say in the PR why it is cluster-wide")
            if kind == "Namespace" and meta.get("name") not in NAMESPACES:
                report("error", "namespace", ref, f"not one of {sorted(NAMESPACES)}")
        ns = "" if kind in CLUSTER_SCOPED else meta.get("namespace") or a.default_namespace
        if kind not in CLUSTER_SCOPED:
            if ns not in NAMESPACES:
                report("error", "namespace", ref, f"namespace '{ns or 'unset'}' not one of {sorted(NAMESPACES)}")

        if kind == "Secret" and a.env == "vm" and (obj.get("data") or obj.get("stringData")):
            report("error", "secret", ref, "Secrets with values are created by the owner, not in Git (fake ones go in e2e/)")
        if vm_only and kind == "Secret" and (
                obj.get("type") == "kubernetes.io/service-account-token"
                or "kubernetes.io/service-account.name" in (meta.get("annotations") or {})):
            report("error", "sa-token", ref, "a token Secret hands out any ServiceAccount's rights in its namespace")

        if vm_only and kind == "Namespace":
            enforce = (meta.get("labels") or {}).get("pod-security.kubernetes.io/enforce")
            if enforce not in PSA_OK:
                report("error", "pod-security", ref, f"enforce '{enforce}' is not baseline or restricted")
            if meta.get("name") not in deny:
                report("error", "default-deny", ref, "no NetworkPolicy default-deny (podSelector {}, Ingress + Egress)")
        if vm_only and kind in ADMISSION:
            report("error", "admission", ref, "admission webhooks and policies can rewrite or allow anything")
        if vm_only and kind in ("ClusterRole", "Role", "ClusterRoleBinding", "RoleBinding"):
            for msg in rbac_findings(obj, ns, local_roles):
                report("error", "rbac", ref, f"{msg} (exempt it in policy-exemptions: owner-approved)")
        if vm_only and kind == "NetworkPolicy":
            for msg in netpol_findings(obj):
                report("error", "netpol", ref, f"{msg} (exempt it in policy-exemptions: owner-approved)")

        if kind not in WORKLOADS:
            continue
        spec = pod_spec(obj)
        if vm_only:
            for msg in workload_findings(spec, ns, local_sas):
                report("error", "workload", ref, f"{msg} (exempt it in policy-exemptions: owner-approved)")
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
