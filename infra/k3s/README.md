# infra/k3s: cluster baseline

Landing-zone guardrails every lab namespace inherits (ADR 0011): `platform`, `identity`,
`tools`, `agents`, `observability`, `portal`, `data`, `cert-manager`, `flux-system`, plus `lab-smoke`. k3s itself
is installed by `deploy/bootstrap-vm.sh`.

Each namespace gets:
- **Pod Security** `baseline` enforced, `restricted` warn/audit.
- **LimitRange** `container-defaults`: 50m/64Mi requests, 500m/256Mi limits, max 2Gi.
- **ResourceQuota** `memory` (`manifests/<ns>.yaml`; requests = limits, up to 20 pods). Ceilings,
  not reservations. Raise it in the PR that grows the component.
- **NetworkPolicies** `default-deny` + `allow-dns`. Components ship their own allows.

## Gotchas

- `s.sh()` returns stdout then stderr, and busybox `wget` writes a TLS note to stderr on every
  HTTPS call: look for a marker line (`"OK" in out.splitlines()`), never `endswith`.
- A container with a memory request > 256Mi and no limit is rejected (default limit 256Mi).
  Always set both.
- Cross-namespace traffic needs two policies (client egress + server ingress). Put
  `namespaceSelector` and `podSelector` in the **same** `from`/`to` item.
- A new pod is unfiltered for a moment until kube-router programs it: smokes probe from settled
  pods (`SETTLE`), never from `kubectl run --rm`.
- `install.sh` applies with field manager `lab-infra-k3s` before Flux exists (fresh k3d);
  Flux then takes over.
- `lab-smoke` is PSA `privileged` with no NetworkPolicy; admission policy `lab-smoke-probes`
  admits only unprivileged `hostNetwork` probe pods. `manifests/lab-smoke.yaml` is guarded.
- Verify identity `kube-system/lab-smoke`: read everything except Secrets, create
  SubjectAccessReviews. Nothing else.

Docs: Kubernetes v1.36 Pod Security Admission, LimitRange, ResourceQuota, Network Policies.
