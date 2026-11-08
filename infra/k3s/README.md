# infra/k3s: cluster baseline

**Phase:** 1 · **Status:** live (#6) · **Decision:** ADR 0011

This component creates the five lab namespaces: `platform`, `identity`, `tools`, `agents` and
`observability`. Each one gets three things:

- **Pod Security labels**: `baseline` is enforced; `restricted` only warns and audits.
- **A LimitRange**: default requests and limits for any container that sets none, and at most
  2Gi of memory per container.
- **A ResourceQuota**: a memory ceiling and at most 20 pods.

The idea is that no workload can starve the 8 GB VM or run privileged. k3s itself is installed
by `deploy/bootstrap-vm.sh`; the pinned version is in `docs/architecture.md` §9.

**Enterprise mapping:** platform infrastructure, "controls in infrastructure, not in workflows".
These are the guardrails a landing zone gives each tenant: quotas, defaults and a security
baseline that tenants inherit and can't opt out of.

## Install

`install.sh` runs `kubectl apply --server-side --field-manager=lab-infra-k3s -k manifests/`,
then waits until every quota reports its status. Re-running it changes nothing.

It uses its own field manager because the `e2e-hello` test fixture applies `tools` without
labels under kubectl's default manager. If both used the same manager, the fixture's apply
would delete the Pod Security labels.

The deploy identity is cluster-admin (ADR 0010), so namespaces need no new rights.

## Verify

`smoke.sh` runs one check per acceptance criterion in each namespace. Its test pods are
server-side dry runs: admission runs in full (LimitRanger, ResourceQuota, PodSecurity), but
nothing is stored and no quota is used.

```bash
kubectl get ns -L pod-security.kubernetes.io/enforce,pod-security.kubernetes.io/warn
```

```bash
kubectl -n tools describe resourcequota memory
```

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

## Resources and secrets

No pods of its own. Secrets: none.

## Docs (Kubernetes v1.36, the pinned k3s)

- [Pod Security Admission](https://kubernetes.io/docs/concepts/security/pod-security-admission/)
  and [Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/)
- [LimitRange](https://kubernetes.io/docs/concepts/policy/limit-range/)
- [ResourceQuota](https://kubernetes.io/docs/concepts/policy/resource-quotas/)
