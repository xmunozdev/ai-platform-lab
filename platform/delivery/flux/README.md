# flux

GitOps agent (ADR 0021, like the AKS Flux extension): on the VM it pulls `main` and applies
`clusters/vm` (itself + every component). source-, kustomize- and helm-controller only, in
`flux-system`; kustomize/helm are cluster-admin.

- `manifests/gotk-components.yaml` is the untouched `flux install --export`; lab changes are
  patches in `manifests/kustomization.yaml` (no upstream Namespace/NetworkPolicies, CRDs never
  pruned, smaller resources, `--override-manager=lab-<component>`,
  `DisableChartDigestTracking`). `check.sh` fails if the export was edited.
- `clusters/vm/`: GitRepository `lab` (SSH, every 1m), Kustomizations `flux-system` and
  `lab-root` (`clusters/vm/components`).
- `install.sh` only bootstraps a new VM: creates Secret `lab-git` (ed25519, generated on the VM,
  prints only the public key) and applies `clusters/vm`. Owner adds the key read-only in
  GitHub → Deploy keys.
- e2e: `e2e.sh` pushes the working tree to a k3d registry as OCIRepository `lab`.
- Drift: Flux reverts fields it set, re-creates deleted objects, and also drops plain `kubectl`
  additions on Kustomization objects (it takes over kubectl's field managers).
- Contract for Flux-managed components: `k8s-component` skill → Flux.

## Upgrade

1. Bump `FLUX_VERSION` + `FLUX_SHA256` in `scripts/install-tools.sh`, run it.
2. `flux install --export --components=source-controller,kustomize-controller,helm-controller > platform/delivery/flux/manifests/gotk-components.yaml`
3. `scripts/render.sh platform/delivery/flux` (patches still apply), `scripts/check.sh`.

Docs: https://fluxcd.io/flux/ (v2.10)
