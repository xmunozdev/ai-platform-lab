# ADR 0021: GitOps pull with Flux

**Status:** Accepted · 2026-11-13 (supersedes ADR 0008; verify scope: ADR 0022)

**Context:** the SSH push kept a cluster-admin key in CI and had no drift detection.

**Decision:**
- Flux (source, kustomize, helm controllers) pulls `main` with a read-only deploy key generated
  on the VM, and applies `clusters/vm`: each component one top-level Kustomization
  (`dependsOn` = `deps`), charts as HelmReleases (rollback, drift detection, adopted in place).
  One cluster-admin reconciler. Namespaces, CRDs, PVCs never pruned.
- A verify agent on the VM (systemd timer, `lab-smoke` read-only identity) posts `vm-smoke` and
  opens a `fix:` issue on red, with a fine-grained token (statuses + issues).
- e2e runs Flux on k3d from an OCI artifact of the working tree.
- The push path is gone; `Edge check` (internet probes, no credential) runs after `vm-smoke`.

**Consequences:** CI holds no SSH key or cluster credential. Drift on Git-set fields is reverted.
A bad commit stays live until a fix merges (Helm upgrades roll back at once). The VM holds a
GitHub token that can't push code (rotate yearly).

**Enterprise:** pull-based GitOps (AKS Flux extension, Argo CD): clusters fetch desired state,
pipelines hold no cluster credentials.
