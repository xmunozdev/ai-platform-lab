# infra/k3s: cluster baseline

**Phase:** 1 · **Status:** live (#6, #8) · **Decision:** ADR 0011

This component creates the seven lab namespaces: `platform`, `identity`, `tools`, `agents`,
`observability`, `cert-manager` (#80) and `flux-system` (#136), plus `lab-smoke` for smoke probes
only, with the verify identity's rights (#142, [below](#the-verify-identity-lab-smoke-142)).
Each lab namespace gets four things:

- **Pod Security labels**: `baseline` is enforced; `restricted` only warns and audits.
- **A LimitRange**: default requests and limits for any container that sets none, and at most
  2Gi of memory per container.
- **A ResourceQuota**: a memory ceiling and at most 20 pods.
- **A default-deny network**: no ingress, no egress, except DNS (see [Network baseline](#network-baseline)).

The idea is that no workload can starve the 8 GB VM, run privileged, or talk to anything nobody
reviewed. k3s itself is installed
by `deploy/bootstrap-vm.sh`; the pinned version is in `docs/architecture.md` §9.

**Enterprise mapping:** platform infrastructure, "controls in infrastructure, not in workflows".
These are the guardrails a landing zone gives each tenant: quotas, defaults, a security
baseline and network isolation that tenants inherit and can't opt out of. Zero-trust networking:
an agent hijacked by prompt injection can't reach other namespaces or the internet unless a
reviewed policy allows it.

## Install

Flux applies it (#138, ADR 0021). `flux/sync.yaml` is Kustomization `infra-k3s`:

- path `./infra/k3s/manifests`, no `dependsOn` (no deps), prune on, `deletionPolicy: Orphan`;
- `wait: true` plus a CEL health check (`has(status.hard)`) on every ResourceQuota, which
  replaces the old quota wait. A new quota has no status until its controller fills it, and
  pods are refused until then.

Every Namespace carries `kustomize.toolkit.fluxcd.io/prune: disabled` (a patch in
`manifests/kustomization.yaml`), so Flux never deletes one. On the VM, `lab-root` applies
`flux/` from `main` and `deploy.sh` skips `install.sh`.

`install.sh` has two paths:

- **Flux installed:** it applies the Flux objects (`flux/e2e` on k3d) and waits until they are
  Ready at the current revision (`scripts/lib/flux.sh`).
- **Before Flux exists** (a fresh k3d, where `platform/flux` needs `flux-system` first): it
  applies `manifests/` itself with field manager `lab-infra-k3s`, then waits for the quotas.
  `scripts/e2e.sh` re-runs it once Flux is up, which hands the objects over to Flux.
  kustomize-controller takes over the `lab-infra-k3s` fields (`--override-manager`).

The own field manager exists because the `e2e-hello` test fixture applies `tools` without
labels under kubectl's default manager. If both used the same manager, the fixture's apply
would delete the Pod Security labels.

The deploy identity is cluster-admin (ADR 0010), so namespaces need no new rights. The
ClusterRoles, bindings and admission policies of `lab-smoke.yaml` are cluster-scoped (guarded).

## Verify

`smoke.sh` runs one check per acceptance criterion of #6 and #8. The #6 test pods are
server-side dry runs: admission runs in full (LimitRanger, ResourceQuota, PodSecurity), but
nothing is stored and no quota is used. The #8 checks need real traffic. They start a busybox
client in `tools`, nginx servers in `platform` and `tools`, and a control client in `lab-smoke`,
all labelled `smoke=k3s-net`, and delete them on exit (about 20 seconds in all).

The internet check (#8 AC4) is only meaningful if the control pod in `lab-smoke` reaches
`https://example.com`. If it can't, the check prints `SKIP` locally, but `FAIL`s on GitHub
runners and the VM, where it must run for real.

```bash
kubectl get ns -L pod-security.kubernetes.io/enforce,pod-security.kubernetes.io/warn
```

```bash
kubectl -n tools describe resourcequota memory
```

```bash
kubectl get networkpolicy -A
```

The #142 checks prove the verify identity (next section): a `can-i` matrix through
SubjectAccessReviews (it works as any caller, `lab-smoke` included) and, as `lab-smoke`
(impersonated by an admin, itself on the VM), server dry runs that the two policies deny.

## The verify identity `lab-smoke` (#142)

`manifests/lab-smoke.yaml` holds what the VM verify agent (`deploy/verify.sh`) may do. Its
ServiceAccount `kube-system/lab-smoke`, token and kubeconfig come from `deploy/bootstrap-vm.sh`,
like `lab-inspector`. It runs every component's `smoke.sh`, so it gets exactly what they need:

| Right | Where | Why |
|---|---|---|
| get/list/watch all core resources but Secrets, and every API group the lab uses | cluster | checks, `flux_ready.py` inventories |
| create/delete Pods, `pods/exec` | the 7 lab namespaces + `lab-smoke` | probe pods |
| get `pods/proxy`, `services/proxy` | `platform`, `observability` | metrics and the gateway's answer through the API server |
| patch Kustomizations, GitRepositories | `flux-system` | reconcile requests (`flux_ready`) |
| create Certificates | `cert-manager` | the webhook check, as dry runs only |
| create SubjectAccessReviews | cluster | "can X do Y?" checks without impersonation (it can read anyone's rights: information only) |

Nothing in `kube-system` or `default`, no Secrets, no Deployments, no NetworkPolicies, no RBAC.
RBAC can't limit fields, so four ValidatingAdmissionPolicies narrow it:

- **`lab-smoke-probes`** (namespace `lab-smoke`): the node-side probes ("on the VM": loopback
  NodePorts, the internet's and the browser's path) need `hostNetwork`, which the lab
  namespaces' PSA `baseline` forbids. So `lab-smoke` is PSA `privileged` (and has no
  NetworkPolicy: `hostNetwork` pods bypass them, and the #8 internet control needs open egress),
  and the policy admits only `hostNetwork`: no privileged, host PID/IPC, host paths or other
  volumes than emptyDir, Secret env, ports or service-account token; non-root, drop ALL.
- **`lab-smoke-pods`** and **`lab-smoke-exec`** (requests by `lab-smoke`, every namespace): its
  pods run as ServiceAccount `default` with no Secret or host volumes (Secret env only in
  `identity`), and it may `exec` only into `smoke-*` probes (app pods only in `identity`,
  `agents`). Otherwise a pod as, or an exec into, e.g. kustomize-controller would hand it a
  cluster-admin token.
- **`lab-smoke-writes`** (requests by `lab-smoke`): on Flux objects only the
  `reconcile.fluxcd.io/requestedAt` annotation may change (a `spec.patches` or `ownerReferences` edit would make the
  cluster-admin reconciler apply anything); Certificates only as server dry runs.

Smoke checks that read Secret values (`check-secret*.sh`, `lab-git`, the public certificate's
Secret, `helm get values/manifest`) print `SKIP` when `auth can-i get secrets` says no
(`helm_list` reads the HelmRelease status instead); Flux and their consumers' readiness
cover them. Known limit: a pod `lab-smoke` starts in a lab namespace could mount that
namespace's Secrets, so this stops direct reads, not reads through a pod.

## Defaults and quotas

The defaults are the same in every namespace (LimitRange `container-defaults`):

| | CPU | Memory |
|---|---|---|
| Default request | 50m | 64Mi |
| Default limit | 500m | 256Mi |
| Max per container | – | 2Gi |

Each namespace has its own quota (ResourceQuota `memory`; `requests.memory` and
`limits.memory` share the value):

| Namespace | Memory | Pods |
|---|---|---|
| platform | 1.5Gi | 20 |
| identity | 1.5Gi | 20 |
| agents | 1.5Gi | 20 |
| tools | 512Mi | 20 |
| observability | 512Mi | 20 |
| cert-manager | 768Mi | 20 |
| flux-system | 1.5Gi | 20 |

There is no CPU quota: CPU is compressible, and the defaults are enough for now.

A pod whose memory request or limit would exceed what's left of the quota is rejected with
`exceeded quota`. One gotcha: a container that sets a memory request above 256Mi but no limit
is rejected too, because it gets the 256Mi default limit and its request would be above it.
Always set both.

### Raising a quota

Raise it in the PR that adds or grows the component, not separately:

1. Edit `manifests/<namespace>.yaml`.
2. Update the namespace quota table in `docs/architecture.md` §7 and this table.
3. Update `QUOTA` (memory) and the `20` (pods) in `smoke.sh`: AC3 checks the exact values.
4. Say in the PR which `kubectl top` numbers justify the change.

`smoke.sh` dry-runs a default pod (64Mi/256Mi) in every namespace. If a namespace has less than
256Mi of quota left, that pod is rejected and the deploy smoke fails. That is the signal to raise
the quota or trim a component.

The quotas are ceilings, not reservations. Their sum can exceed the free RAM, so sizing each
component is the real cap.

## Pod Security levels

Pod Security Admission is built into the API server and reads three namespace labels:

| Label | Level | Effect |
|---|---|---|
| `pod-security.kubernetes.io/enforce` | baseline | Pods that break it are **rejected**: privileged, host namespaces/ports/paths, added capabilities. |
| `pod-security.kubernetes.io/warn` | restricted | The client gets a warning, and the pod is admitted. |
| `pod-security.kubernetes.io/audit` | restricted | The violation is recorded in the API audit log. |

`restricted` also requires `runAsNonRoot`, `allowPrivilegeEscalation: false`, dropping all
capabilities and a seccomp profile. Our components aim for it (see the `k8s-component`
skill), and the warnings show what's left.

The levels follow the `latest` policy of the cluster's version. A
`pod-security.kubernetes.io/enforce-version` label could pin them. `kube-system` stays
unlabelled (privileged) for k3s's own add-ons.

## Network baseline

Every lab namespace has two NetworkPolicies (`manifests/network-policies.yaml`):

| Policy | Selects | Effect |
|---|---|---|
| `default-deny` | all pods | `Ingress` and `Egress` with no rules: nothing in, nothing out |
| `allow-dns` | all pods | egress UDP/TCP 53 to `k8s-app=kube-dns` pods in `kube-system` |

NetworkPolicies are allow-lists that add up. Once any policy selects a pod for a direction,
only traffic that some policy allows gets through. Same-namespace traffic is denied too.
`kube-system` and `default` have no policies, so k3s add-ons keep working. k3s enforces the
policies with its embedded kube-router controller; no extra CNI is needed.

### How a component opens traffic

Each component ships its own policies in its folder, next to its manifests or chart. They open
only what it needs, in both directions, and come with a smoke check that something else is
still blocked (see the `k8s-component` skill). Traffic between two namespaces needs two
policies: egress on the client side and ingress on the server side. For example, to let
agentgateway call an MCP server in `tools`:

```yaml
# platform/agentgateway: egress from the gateway to the MCP server
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: gateway-to-tools, namespace: platform}
spec:
  podSelector: {matchLabels: {app.kubernetes.io/name: agentgateway}}
  policyTypes: [Egress]
  egress:
    - to:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: tools}}
          podSelector: {matchLabels: {app: contoso-hr}}
      ports: [{port: 8080}]
---
# tools/contoso-hr: ingress from the gateway only
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: hr-from-gateway, namespace: tools}
spec:
  podSelector: {matchLabels: {app: contoso-hr}}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: platform}}
          podSelector: {matchLabels: {app.kubernetes.io/name: agentgateway}}
      ports: [{port: 8080}]
```

Put `namespaceSelector` and `podSelector` in the **same** `to`/`from` item, which means "these pods
in that namespace". As two separate items they mean "any pod in that namespace, or these pods
in mine". Egress to the internet (model APIs, SaaS) uses `ipBlock`, because NetworkPolicies
can't match hostnames. It comes in Phase 2, with the gateway. NetworkPolicy changes are guarded,
so those PRs are `needs-human`.

### New pods are open for a moment

The policy controller programs a pod's firewall rules shortly **after** the pod starts. Until
then, the pod's own egress is not filtered. On k3d, a `kubectl run --rm` pod reached
`https://example.com` through `default-deny`, and a long-lived pod in the same namespace was
blocked. The Kubernetes docs warn about this ("Pod lifecycle"). So:

- Smoke checks probe from pods that have been running for a few seconds (`SETTLE` in
  `smoke.sh`), never from a fresh `kubectl run --rm` pod.
- A component that must not leak even at startup shouldn't rely on that window being short.
  For example, it can make its first call only after it's ready.

## Resources and secrets

No pods of its own; the #8 smoke pods are tiny (10m/16Mi requests, 32–64Mi limits) and
short-lived. Secrets: none.

## Docs (Kubernetes v1.36, the pinned k3s)

- [Pod Security Admission](https://kubernetes.io/docs/concepts/security/pod-security-admission/)
  and [Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/)
- [LimitRange](https://kubernetes.io/docs/concepts/policy/limit-range/)
- [ResourceQuota](https://kubernetes.io/docs/concepts/policy/resource-quotas/)
- [Network Policies](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
  (see "Pod lifecycle")
