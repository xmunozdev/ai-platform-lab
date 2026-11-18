---
name: k8s-component
description: The ai-platform-lab component contract - folder layout, install.sh, smoke.sh, deps, e2e stand-ins, limits, pinning, NetworkPolicies, secrets. Load before adding or changing anything under infra/ or platform/.
---

# Component contract

`scripts/check.sh` enforces the mechanical parts (files present, renders, `scripts/policy.py`:
limits, pinned images, namespaces, no Secret values; kubeconform; listed in the architecture
doc). `scripts/e2e.sh` proves install, idempotency and smoke checks on k3d.

Every deployable unit is one folder: `infra/k3s/` or `platform/<name>/`. The same Flux objects
(or `install.sh`) apply on the throwaway k3d cluster (`scripts/e2e.sh`, ADR 0009) and on the VM
(Flux, ADR 0021), so what passes e2e is exactly what deploys. Smokes run on k3d only (ADR 0022).

```
platform/<name>/
  README.md        what it is, enterprise mapping, install, verify, resources, secrets needed,
                   docs link for the pinned version
  install.sh       idempotent install/upgrade (contract below)
  smoke.sh         outcome checks (contract below)
  deps             components that must be installed first, one path per line (e.g. infra/k3s)
  chart.env        Helm only: CHART_REPO, CHART, CHART_VERSION, RELEASE, NAMESPACE (install.sh
                   sources it; scripts/render.sh and check.sh read it, so the pin lives once)
  values.yaml      Helm values (charts) and/or manifests/ with a kustomization.yaml (sets namespace:)
  policy-exemptions optional: `<rule> <Kind>/<name>  # reason` per line, for upstream charts that
                   break a rule we can't fix via values (reason required; reviewer checks it)
  values-e2e.yaml  optional overrides for the throwaway cluster (stand-ins, smaller limits)
  e2e/             optional, e2e only: fake Secrets, stand-ins (mock LLM, trace receiver)
```

## install.sh

- `set -euo pipefail`. Inputs from env: `KUBE_CONTEXT` (always pass `--context` /
  `--kube-context`), `LAB_ENV` (`e2e` | `vm`).
- Charts: `source chart.env`, then `helm upgrade --install "$RELEASE" "$CHART" --repo
  "$CHART_REPO" --version "$CHART_VERSION" -n "$NAMESPACE" -f values.yaml [-f values-$LAB_ENV.yaml]
  --atomic --wait --timeout 5m`. Plain manifests:
  `kubectl apply --server-side -k manifests/`, then `kubectl rollout status` for each workload.
- If `LAB_ENV=e2e` and `e2e/` exists, apply it first. Never create real Secrets: on the VM they
  exist already (the owner creates them, see README); fail with a clear message if missing.
- Re-running with no changes must succeed and change nothing.

## smoke.sh

- `set -uo pipefail`; prints `ok <what>` or `FAIL <what>: <detail>`; exits non-zero if any
  check failed. Runs all checks even after a failure. Runs on k3d only (ADR 0022).
- Outcome checks only, at most 5 new ones per issue (usually 2–3):
  - one request through the real path gets the expected answer;
  - each security boundary the change adds: the denied case, plus a control that proves the
    allowed path works in the same run (control fails → print `SKIP`, never `ok`).
- Never check:
  - fields of objects that come from this repo's manifests or values (images, chart versions,
    requests/limits, securityContext, ports, PVC settings): `scripts/policy.py` and Git cover them;
  - what an upstream product documents (Flux drift and pruning, Helm adoption, field managers);
  - README or docs text;
  - anything only the VM has (real providers, Atlassian, Let's Encrypt): no new `LAB_ENV=vm`
    branches.
- Check from inside the cluster with a pinned curl/busybox pod; use the stand-ins in `e2e/`.
- Never assert the absence of something a later issue will add.
- Slow checks (minutes of waiting: expiry, eviction, scrapes) that aren't a boundary's only
  proof run nightly only: `if smoke_full; then … else echo "SKIP <what> (nightly: SMOKE_FULL=1)"; fi`
  (`scripts/lib/smoke.sh`; `e2e.sh --all` sets it). PRs and `--reuse` skip them.
- Existing checks: leave them. If one of the "never check" kind breaks or needs editing while
  you change a component, delete it. No cleanup sweeps.

## Rules every component follows

- **Namespaces**: `platform`, `identity`, `tools`, `agents`, `observability` only, plus
  `cert-manager` for cert-manager itself (#80), `flux-system` for Flux itself (#136) and
  `lab-smoke` for smoke probes only (#142).
- **Resources**: every container (init and sidecars too) has CPU/memory requests and limits.
  Add or update its row in `docs/architecture.md` §7; size from `kubectl top` on the VM, not k3d.
- **Pinning**: chart `--version` and image tags are exact (never `latest` or floating tags). Add
  or update the row in `docs/architecture.md` §9 Versions. Before writing config, read the docs
  for that exact version (agentgateway, agentregistry, kagent, OpenCode are 0.x and change fast);
  link them in the README. If the product behaves differently from its docs → blocked protocol.
- **Network**: namespaces are default-deny (`infra/k3s`). Each component ships the
  NetworkPolicies for the traffic it needs (ingress from whom, egress to where, DNS) and a smoke
  check that something *not* allowed is blocked. `policy.py` rejects policies that admit every
  peer, the internet in, or the internet out beyond :443 (ADR 0023).
- **Security context**: `runAsNonRoot`, `allowPrivilegeEscalation: false`, drop all capabilities,
  `readOnlyRootFilesystem` where the image allows it. ServiceAccounts with least-privilege RBAC.
- **Secrets**: referenced by name only; the README lists each one (name, namespace, keys, who
  creates it). Values never in Git, logs, PRs or chat. Fake e2e Secrets use obviously fake values.
- **Data**: fake Contoso data only.
- **Architecture doc**: the component appears in `docs/architecture.md` §3 and in the §2.1
  diagram (in its namespace, with its real edges); flows it takes part in are drawn in §5.
- **Cluster-scoped resources** (CRDs, ClusterRoles, namespaces) are allowed; say why in the PR.
  `policy.py` rejects dangerous RBAC (`cluster-admin` bindings, `escalate`/`bind`/`impersonate`,
  `*` on built-in groups, cluster-wide Secret reads). A real need → a `policy-exemptions` line
  `<rule> <Kind>/<name>  # reason`; that file is guarded, so the owner approves it (ADR 0023).
  It also rejects host access (privileged, hostPath, host network/PID/IPC), a ServiceAccount the
  component doesn't define, admission webhooks/policies, and namespaces without PSA baseline or
  `default-deny`. A component's `flux/` folder is guarded: Flux applies it as cluster-admin.

## Flux (ADR 0021, Phase 4b)

Flux (`platform/flux`) pulls `main` on the VM and applies `clusters/vm/` (Kustomization
`flux-system`: Flux itself + its sync objects) and `clusters/vm/components/` (Kustomization
`lab-root`). The conversion issues (#138-#141) move components onto it with this contract:

- **Where**: a component's Flux objects live in `<component>/flux/`, all in `flux-system`:
  - `kustomization.yaml` + `sync.yaml`: ONE Flux `Kustomization`, named after the component
    (`infra/k3s` → `infra-k3s`, `platform/x` → `x`);
  - its path is `manifests/` directly, or `<component>/flux/release/` when there is a chart:
    `../../manifests` plus `helmrelease.yaml` (chart `OCIRepository` `<name>-chart` at the
    `chart.env` pin, `HelmRelease`, values from a generated ConfigMap of `values.yaml`).
  That folder is the one definition for the VM and e2e; e2e differences go in an overlay
  (`<component>/flux/e2e/`, `resources: [../sync.yaml]`, built with `--load-restrictor
  LoadRestrictionsNone` like Flux does), VM-only patches in `clusters/vm/components/`. Adding the line
  `- ../../../<component>/flux` to `clusters/vm/components/kustomization.yaml` makes it
  Flux-managed on the VM (`flux_managed` in `scripts/lib/components.sh`); `check.sh` fails a
  component that isn't listed, since nothing else would apply it.
- **Order**: only the top-level Kustomization has `spec.dependsOn`, and it lists exactly the
  components in `deps` by Flux name. Flux can't depend across kinds (a HelmRelease can't wait for
  a Kustomization), so nested HelmReleases have none; the parent's `wait: true` holds dependents
  back until they are Ready. `scripts/lib/flux_check.py` (check.sh) enforces both.
- **Waits**: `wait: true` (plus `healthCheckExprs` for kinds kstatus can't read, e.g.
  ResourceQuota, or Gateway API/agentgateway conditions like Accepted, Programmed, Attached) and
  `timeout` on the Kustomization, and the HelmRelease's own readiness, replace the `rollout
  status`/`wait` lines of `install.sh`. `deletionPolicy: Orphan`. Objects a controller creates at
  runtime (the agentgateway proxy Deployment) are in no inventory, and `wait: true` ignores
  `healthChecks`: then `wait: false` with an explicit `healthChecks` list (#139, agentgateway).
  `flux_check.py` allows only these two shapes.
- **HelmRelease**: `releaseName`, `targetNamespace` and `storageNamespace` = `chart.env`'s
  `RELEASE`/`NAMESPACE` (helm-controller then adopts the existing release; the defaults would
  install a second one), `upgrade.remediation.strategy: rollback`, `driftDetection.mode: enabled`.
- **Scripts**: `install.sh` sources `scripts/lib/flux.sh` and calls `flux_apply <component>`
  (applies the Flux objects, waits until Ready at the current revision); `smoke.sh` keeps its
  outcome checks. Don't add checks of Flux or Helm behaviour itself (ADR 0022).
- **Takeover**: add `--override-manager=lab-<component>` to kustomize-controller
  (`platform/flux/manifests/kustomization.yaml`), and prove it once with
  `scripts/e2e.sh --takeover origin/main <components>` (old `install.sh` first, then Flux:
  same UIDs, Helm release upgraded in place).
- **Owner values** (site IDs, hostnames): `postBuild.substituteFrom: [{kind: ConfigMap, name:
  lab-settings}]`, the owner's ONE ConfigMap in `flux-system` (Flux reads it only from the
  Kustomization's namespace; #139, #152). A new value is a new key there (owner step in a
  `human-task`), never a value in Git; e2e applies a fake copy. Secrets stay referenced by name
  where they are. In a substituted path write any literal `${…}` as `$${…}`; `flux_check.py`
  fails if the substituted build changes more than the `${var}`s. Generated values ConfigMaps
  carry `kustomize.toolkit.fluxcd.io/substitute: disabled`.
- **Preflights** (`check-secret.sh`, …): Flux applies without them; `install.sh` still runs them
  in e2e.
- **Never pruned**: Namespaces and CRDs carry the annotation
  `kustomize.toolkit.fluxcd.io/prune: disabled` (deleting them deletes everything inside).
- **Deleting**: to remove everything a Kustomization applied, empty its path
  (`resources: []`), never delete the folder: a missing path fails and prunes nothing.
- **e2e**: `scripts/e2e.sh` pushes the working tree to a local registry as OCIRepository `lab`
  (`platform/flux/e2e/push.sh`). Flux objects reference `sourceRef: {kind: GitRepository, name:
  lab}`; the component's e2e overlay patches only `kind: OCIRepository` (same name, same paths),
  plus, for charts, a `spec.patches` that points the chart OCIRepository at the k3d registry,
  where `e2e.sh` mirrors it (sandbox pods have no internet). `e2e.sh` installs `platform/flux`
  right after `infra/k3s` whenever a Flux-managed component is in the run.
- **Deploy key**: Secret `lab-git` is the one Secret the lab generates itself (`platform/flux/
  install.sh`, private key never leaves the VM, only the public key is printed). Every other
  Secret is still created by the owner.
