# ADR 0021: GitOps pull with Flux; smoke runs on the VM

- **Status:** Accepted (supersedes ADR 0008; amends ADR 0010)
- **Date:** 2026-11-13
- **Phase:** 4b

## Context
ADR 0008 pushes over SSH from Actions with a cluster-admin deploy key, no drift detection.
Smoke checks create probe pods and `exec`, so they can't run with a read-only identity, and the
Inspect workflow uses the same SSH key.

## Options considered
1. Keep push, add a drift job: two systems, key stays in CI.
2. Flux pulls `main`; smoke from a self-hosted runner on the VM: merged workflows run next to
   a cluster credential.
3. Flux pulls `main`; a small verify agent on the VM runs the smoke and reports to GitHub.

## Decision
Option 3. Flux (source, kustomize, helm controllers only) pulls `main` with a read-only deploy key and
applies every component as a `Kustomization` or `HelmRelease`, with `dependsOn` from `deps`.
One cluster-admin reconciler, the trust `lab-deployer` had. HelmReleases roll back on a failed
upgrade and detect drift. Namespaces and CRDs are never pruned.
- **Verify:** a systemd timer on the VM waits until Flux is Ready at a new commit, runs every
  `smoke.sh` as `lab-smoke` (probe pods and `exec` in the lab namespaces, no Secret values) and
  posts commit status `vm-smoke` with a fine-grained token (statuses + issues, this repo only).
- **Red:** the agent opens a `fix:` issue with Flux messages and inspect output; a workflow opens a
  revert PR that Automerge merges when green (guarded paths still wait for the owner).
- **e2e:** Flux on k3d applies an OCI artifact of the PR tree from a local registry (no GitHub).
- On-demand Inspect and the deploy SSH key go away; the internet port/TLS checks stay in Actions.

**Amendment (2026-11-13, #137):** the owner has no shell on the VM, so the bootstrap runs through
the push path: `platform/flux/install.sh` generates the deploy key on the VM (only the public key
is printed) and applies `clusters/vm`; the owner adds the key in GitHub settings.

**Amendment (2026-11-15, #138):** `dependsOn` can't cross kinds, so each component has one
top-level Kustomization (`dependsOn` = `deps`, `wait: true`) that applies its HelmRelease; Helm
releases are adopted in place (same name and storage namespace), kustomize-controller takes
over `lab-<component>` field managers (`--override-manager`), and helm-controller keeps the
pinned chart version (`DisableChartDigestTracking`). Until #146, a `deploy.sh` rollback can't
roll back Flux-managed components: only a revert PR (or HelmRelease remediation) does.

**Amendment (2026-11-16, #142):** the node-side smoke probes need `hostNetwork`, so the verify
identity gets a sixth namespace, `lab-smoke` (PSA privileged), where an admission policy admits
only `hostNetwork` pods with nothing else; a second policy limits its Flux writes to reconcile
requests. The agent takes the commit from Flux's artifact (sha256 checked), so its token needs no
Contents access. Secret-value checks SKIP under it.

**Amendment (2026-11-16, ADR 0022):** the verify agent runs no smoke; `vm-smoke` means every
Kustomization and HelmRelease is Ready at the commit. No revert PR (#144 dropped).

**Amendment (2026-11-17, #146):** the push path is gone (deploy user and key, `ssh-entry`,
`deploy.sh`, `lab-deployer`, Inspect). The Deploy workflow became `Edge check`, started by
`vm-smoke` success. The agent keeps the last verified tree for bootstrap re-runs; Flux on a
rebuilt VM is a one-time owner step until #176.

## Consequences
- CI holds no SSH key or cluster credential; inbound stays SSH (owner) + 80/443.
- Drift is reverted every 10 min, for fields in Git. Fields Git never set stay, except what plain
  `kubectl` adds to a Kustomization's object: kustomize-controller drops it (#145, §2.2).
- A deploy is "done" when `vm-smoke` is green on the merge commit, minutes after the merge.
- The VM holds a GitHub token (rotate yearly) that can't push code. A bad commit stays live
  until its revert merges (Helm upgrades roll back at once; plain manifests don't).

## Enterprise takeaway
Pull-based GitOps (Flux/Argo CD, AKS GitOps extension) is the norm: clusters fetch desired state,
pipelines never hold cluster credentials, and drift is corrected. Post-deploy verification and
rollback move into the cluster's side of the fence.
