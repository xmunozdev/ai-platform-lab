# flux

**Phase:** 4b · **Status:** built (#136) · **Decision:** ADR 0021

Flux is the GitOps agent: on the VM it will pull `main` and apply every component, replacing
the SSH push of ADR 0008. Only three controllers run, in namespace `flux-system`:

- **source-controller** fetches sources (Git over SSH, OCI artifacts, Helm charts) and serves
  them as tarballs on its artifact port.
- **kustomize-controller** applies `Kustomization`s (plain manifests, with prune and health checks).
- **helm-controller** installs and upgrades `HelmRelease`s, with rollback and drift detection.

No notification or image controllers: the verify agent on the VM reports deploys (ADR 0021).

**Enterprise mapping:** delivery layer (`docs/architecture.md` §2.2, §4). It is the same thing as
the AKS GitOps extension (Flux) or Argo CD per cluster. The cluster pulls its desired state and
the pipeline holds no cluster credential.

## How it works

- `manifests/gotk-components.yaml` is the untouched output of the pinned CLI (see Upgrade).
  Every lab change is a patch in `manifests/kustomization.yaml`:
  - drop the upstream Namespace (infra/k3s owns `flux-system`, with the lab baseline);
  - drop the upstream NetworkPolicies: `allow-egress` opens all egress;
  - add `kustomize.toolkit.fluxcd.io/prune: disabled` to the CRDs;
  - smaller resources (upstream asks 1Gi per controller).
- The upstream `critical-pods-flux-system` quota stays: the pods use the
  `system-cluster-critical` priority class.
- Upstream's `priorityClassName: system-cluster-critical` stays on the controllers: under memory
  pressure the kubelet evicts lab pods before Flux, which then restores them. Deliberate.
- RBAC is upstream's: kustomize- and helm-controller are bound to `cluster-admin`, the same trust
  as `lab-deployer` (ADR 0010, 0021).
- **VM root** `clusters/vm/` is applied once by the owner (#137). It holds:
  - GitRepository `lab`: `main` over SSH, Secret `lab-git`, every 1m.
  - Kustomization `flux-system`: path `./clusters/vm`. Flux manages itself from
    `platform/flux/manifests` plus these sync objects, so changing them needs no re-bootstrap.
  - Kustomization `lab-root`: path `./clusters/vm/components`, which is empty until #138.
- Until then `deploy.sh` installs this component like any other. A component listed in
  `clusters/vm/components` is skipped by `deploy.sh`, but its smoke still runs (`flux_managed`).
  Between #137 and #138, `deploy.sh` and Flux both apply these same manifests (identical content,
  `--force-conflicts`); #138 stops `deploy.sh` installing `platform/flux`.
  The contract is in the `k8s-component` skill, section "Flux".

## Network (on top of the namespace default-deny + DNS)

| Pods | Direction | Peer | Port |
|---|---|---|---|
| all three controllers | egress | API server (`0.0.0.0/0`, DNAT'd port) | 6443 |
| kustomize-, helm-controller | egress → ingress | source-controller (artifacts) | 9090 |
| source-controller | egress | public IPs (private, CGNAT, link-local, loopback excluded): github.com SSH, chart registries | 22, 443 |
| source-controller (e2e only) | egress | k3d registry container (`172.16.0.0/12`, `192.168.0.0/16`) | 5000 |

Metrics (8080) are not scraped yet, so there is no rule for them.

## Install

`install.sh` does three things:

1. Server-side applies `manifests/` with `--force-conflicts`. After #137, kustomize-controller
   applies the same objects; this keeps `deploy.sh` working until Flux takes over.
2. Waits for the CRDs to be Established and the three rollouts to finish.
3. In e2e only, it then applies `e2e/` (OCIRepository `lab`, the fixture Kustomization, the
   registry egress). This happens after the CRDs, not first as the contract says, because these
   are Flux objects.

Re-running changes nothing.

**e2e source.** When `platform/flux` is in the e2e run, `scripts/e2e.sh` does this:

- starts a k3d registry `k3d-lab-e2e-registry` (`registry:3.0.0`, host `127.0.0.1:5055`);
- runs `e2e/push.sh`, which pushes the working tree (tracked and untracked files) with
  `flux push artifact` as `lab:e2e`;
- OCIRepository `lab` then reads `oci://k3d-lab-e2e-registry:5000/lab`. No GitHub involved.

## Verify

`smoke.sh` runs one check per AC:

- **AC1:** images match the export, and every container has requests and limits.
- **AC2:** namespace baseline and only our policies. A pod in `agents` can't reach
  source-controller; a pod labelled `app=kustomize-controller` can (control).
- **AC3:** the Deployments are Available and the 8 CRDs Established.
- **AC4 (e2e):** `lab` is Ready at the digest the registry serves.
  - On the VM: GitRepository `lab` must be Ready, but only once it exists (#137). Before that the
    check prints `SKIP`.
- **AC5 (e2e):**
  1. Kustomization `lab-fixture` applies ConfigMap `flux-fixture`.
  2. `push.sh --no-fixture` re-pushes the tree with the fixture emptied, and the ConfigMap is
     pruned.
  3. The tree is re-pushed to restore it.

## Resources

| Container | Requests | Limits | k3d, idle after the e2e smoke |
|---|---|---|---|
| source-controller | 50m / 64Mi | 500m / 256Mi | 32Mi |
| kustomize-controller | 50m / 96Mi | 1 / 384Mi | 57Mi |
| helm-controller | 50m / 64Mi | 1 / 384Mi | 16Mi |

That is 224Mi of requests and 1Gi of limits, about 105Mi used on k3d. `GOMEMLIMIT` follows the
limit. Re-measure with `kubectl top` on the VM once components move to Flux: helm-controller
renders charts in memory. Namespace quota: 1.5Gi (`infra/k3s`).

## Secrets

| Secret | Namespace | Keys | Who creates it |
|---|---|---|---|
| `lab-git` | flux-system | `identity`, `identity.pub`, `known_hosts` (read-only deploy key) | owner, in #137 |

None is needed before the bootstrap. In e2e the source is an unauthenticated local registry.

## Upgrade (regenerate the manifests)

1. Read the release notes of the new version and bump `FLUX_VERSION` + `FLUX_SHA256` in
   `scripts/install-tools.sh`, then run it.
2. Regenerate the export:

   ```bash
   flux install --export --components=source-controller,kustomize-controller,helm-controller > platform/flux/manifests/gotk-components.yaml
   ```

3. Update `docs/architecture.md` §9.
4. Check that the patches in `manifests/kustomization.yaml` still apply (`scripts/render.sh platform/flux`).

`scripts/check.sh` fails if the file differs from the export of the installed CLI.

Docs (v2.10): [Flux](https://fluxcd.io/flux/) ·
[release v2.10.0](https://github.com/fluxcd/flux2/releases/tag/v2.10.0) ·
[OCIRepository](https://fluxcd.io/flux/components/source/ocirepositories/) ·
[Kustomization](https://fluxcd.io/flux/components/kustomize/kustomizations/)
