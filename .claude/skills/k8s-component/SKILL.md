---
name: k8s-component
description: The ai-platform-lab component contract - folder layout, install.sh, smoke.sh, deps, e2e stand-ins, limits, pinning, NetworkPolicies, secrets. Load before adding or changing anything under infra/ or platform/.
---

# Component contract

`scripts/check.sh` enforces the mechanical parts (files present, renders, `scripts/policy.py`:
limits, pinned images, namespaces, no Secret values; kubeconform; listed in the architecture
doc). `scripts/e2e.sh` proves install, idempotency and smoke checks on k3d.

Every deployable unit is one folder: `infra/k3s/` or `platform/<name>/`. The same scripts run
on the throwaway k3d cluster (`scripts/e2e.sh`, ADR 0009) and on the VM (`deploy/deploy.sh`,
ADR 0008), so what passes e2e is exactly what deploys.

```
platform/<name>/
  README.md        what it is, enterprise mapping, install, verify, resources, secrets needed,
                   docs link for the pinned version
  install.sh       idempotent install/upgrade (contract below)
  smoke.sh         one check per acceptance criterion (contract below)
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

- `set -euo pipefail`; prints `ok AC<n> <what>` or `FAIL AC<n> <what>: <detail>`; exits non-zero
  if any check failed. Runs all checks even after a failure.
- Use `scripts/tests/fixtures/e2e-hello/smoke.sh` as the template (explicit `if` per AC).
- A "blocked/denied" check needs a control that proves the allowed path works in the same run;
  if the control fails, print `SKIP` for the blocked check, never `ok`.
- Check from inside the cluster (`kubectl run --rm -i --restart=Never` with a pinned
  curl/busybox image) so it works on k3d and on the VM; never depend on the laptop or tunnel.
- Test-first: write the check for an AC before the config that satisfies it, and see it fail.
- Never assert the absence of something a later issue will add (a host answering 404, a route or
  object not existing). Branch on whether the later object exists and keep any control, as
  `platform/public-gateway/smoke.sh` does for `code.lab`. A rollback re-runs the old release's
  install and smoke on top of the new objects (plain manifests aren't pruned), so an old smoke
  that demands absence fails the rollback itself (#108).
- **On the VM the smokes run as `lab-smoke`** (`deploy/verify.sh`, #142; `infra/k3s/README.md`):
  reads everything but Secrets, creates/deletes/execs Pods only in the lab namespaces and
  `lab-smoke`, may only annotate Flux objects with a reconcile request. Use `scripts/lib/smoke.sh`:
  `hostNetwork` probes go in `$SMOKE_NODE_NS` with `$SMOKE_NODE_POD` (no token) and a restricted
  container; a check that reads a Secret's values SKIPs unless `secrets_readable <ns>`; "can X
  do Y" uses `can_as` (a SubjectAccessReview), not `--as`. No Deployment patches, no
  NetworkPolicies or other objects created by the smoke (delete a pod instead of `rollout restart`).
- Checks that need real SaaS (providers, Atlassian, Grafana Cloud) run only when
  `LAB_ENV=vm`; in e2e, assert against the stand-in instead (e.g. mock LLM returns 429 → failover).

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
  check that something *not* allowed is blocked. NetworkPolicy changes are guarded (`needs-human`).
- **Security context**: `runAsNonRoot`, `allowPrivilegeEscalation: false`, drop all capabilities,
  `readOnlyRootFilesystem` where the image allows it. ServiceAccounts with least-privilege RBAC.
- **Secrets**: referenced by name only; the README lists each one (name, namespace, keys, who
  creates it). Values never in Git, logs, PRs or chat. Fake e2e Secrets use obviously fake values.
- **Data**: fake Contoso data only.
- **Architecture doc**: the component appears in `docs/architecture.md` §3 and in the §2.1
  diagram (in its namespace, with its real edges); flows it takes part in are drawn in §5.
- **Cluster-scoped resources** (CRDs, ClusterRoles, namespaces) are allowed but flagged in the
  PR; they make the PR `needs-human` when the deploy identity needs new rights.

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
  Flux-managed: `deploy.sh` then skips its `install.sh` (`flux_managed` in
  `scripts/lib/components.sh`) but still runs its `smoke.sh`.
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
  checks and adds `flux_ready <component>` (#138 AC6: Ready at the OCI digest on k3d, at
  `main@sha1:$LAB_REVISION` on the VM, plus prune annotations, Helm adoption, field managers).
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
- **Preflights** (`check-secret.sh`, …): on the VM Flux applies without them, so `smoke.sh` runs
  them with the same message; `install.sh` still runs them in e2e.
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
- **Smoke**: on the VM, `GitRepository lab` SKIPs until the owner adds the deploy key (#137);
  a component's smoke must not depend on Flux having pulled until it is Flux-managed.
- **Deploy key**: Secret `lab-git` is the one Secret the lab generates itself (`platform/flux/
  install.sh`, private key never leaves the VM, only the public key is printed). Every other
  Secret is still created by the owner.
