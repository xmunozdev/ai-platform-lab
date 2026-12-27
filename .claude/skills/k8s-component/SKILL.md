---
name: k8s-component
description: The ai-platform-lab component contract - folder layout, install.sh, smoke.py, deps, e2e stand-ins, limits, pinning, NetworkPolicies, secrets, Flux wiring. Load before adding or changing anything under infra/, platform/ or tenants/.
---

# Component contract

`scripts/check.sh` enforces the mechanical parts (files, renders, `policy.py`: limits, pins,
namespaces, RBAC, open policies, no Secret values, Openrouter `:free` and last in failover,
realms closed to sign-up with brute-force protection; kubeconform; Flux rules in
`scripts/lib/flux_check.py`). Copy an existing component of the same shape: chart →
`platform/observability/observability`; manifests → `platform/experience/open-webui`; controller-created workload →
`platform/edge/public-gateway`.

## Layout

A component is one folder in its owner's slice (ADR 0049): `platform/<slice>/<name>/` (`edge`, `identity`,
`ai-gateway`, `agent-runtime`, `experience`, `observability`, `delivery`, `tools`) or
`tenants/contoso/<systems|tools|agents>/<name>/`. A slice reads another only through
`deps`, labels, generated catalog output and Flux wiring (`scripts/lib/slice_rules.py`; else `# slice-ok: <why>`); `<name>` is unique in the repo (Flux's name).
Code that scans components matches `infra/`, `platform/` and `tenants/` at any depth: grep for
`platform/*` globs and `| platform/` rows when one moves. Any edit under `app/`, a comment too, needs an image tag bump.

```
README.md          ≤ 40 lines (`check.sh`), reference detail in manifest comments and ADRs: what + enterprise equivalent, deps, gotchas, owner Secrets, docs link
install.sh         e2e installer: e2e/ stand-ins → check-secret.sh → flux_apply <component>;
                   `set -euo pipefail`, uses KUBE_CONTEXT + LAB_ENV, idempotent, never
                   creates real Secrets
smoke.py           outcome checks on k3d (scripts/lib/smoke.py), executable
deps               components needed first, one per line
chart.env          charts only: CHART_REPO, CHART, CHART_VERSION, RELEASE, NAMESPACE (the one pin)
values.yaml        and/or manifests/kustomization.yaml (sets namespace)
values-e2e.yaml, e2e/   stand-ins, fake Secrets (obviously fake values)
mcp-server.yaml    optional, guarded: the catalog entry of an MCP server (`platform/catalog/README.md`, "Add a server we run")
policy-exemptions  optional, guarded: `<rule> <Kind>/<name>  # reason`
flux/              guarded: kustomization.yaml + sync.yaml (one Kustomization named after the
                   component), release/ for charts, e2e/ overlay
```

## smoke.py

- Python 3, standard library, on `scripts/lib/smoke.py` (copy a small one, e.g.
  `platform/edge/cert-manager/smoke.py`): `s.probe(...)` + `s.ready(...)` for settled probe pods,
  `s.check(what, cond, why)`, `s.denial(what, control=..., blocked=...)` (control fails → SKIP,
  never ok), `s.internet(...)`, `Contoso` for realm contoso tokens, `Browser` for the public
  path, `s.flux_ready()`, `s.done()`. Runs on k3d only (e2e); there is no VM branch.
- ≤ 5 new checks per issue: one request through the real path; per new security boundary the
  denial **plus a control** in the same run.
- Never check: fields from our own manifests (images, limits, ports…), upstream product
  behaviour, docs text. Probe from settled in-cluster pods.
- Two tiers: the core one (nightly, < 15 min in all, and PRs that change an authorization path) keeps
  boundary contracts: the happy path and each boundary's denial. Everything else, and any wait, goes
  in the full one (weekly): below `s.core_ends()`, or `if s.full:`.
- A smoke that revokes access removes the group (`ct.group`): a platform role is its IdP groups, so a realm role changes nothing for
  users. A Secret it reads is stripped as the app does: an owner's file ends in a newline.
- Stop a workload with `s.scale(ns, name, 0)`, never `kubectl scale` (Flux restores it within 10 min), and send
  stdin to a pod only through `s.sh(..., input=)` (`kubectl exec -i` can lose it and exit 0).
- Smokes run in any order; never rely on another smoke's state. A check that spends model budget
  runs as a throwaway caller of its component: `BUDGET_USER = "smoke-budget-<name>"` and
  `ct.add_user(BUDGET_USER, groups)`; `code_rules.py` rejects one name in two smokes.
- Name a check by what it proves ("no token → 401"), never by issue or AC number.
- `scripts/lib/code_rules.py` (in `check.sh`) rejects the "never" reads and > 60 checks per
  smoke.py; a read that is itself an outcome (a dry-run pod's defaults, drift Flux must revert)
  ends with `# lint-ok: <why>`. A check of the "never" kind that breaks → delete it.

## Rules

- **Namespaces:** `platform`, `identity`, `tools`, `agents`, `observability`, `portal`, `data` (+ `cert-manager`,
  `flux-system`, `lab-smoke` for their owners only).
  A new namespace: `infra/k3s` (Namespace, quota, default-deny, `install.sh`, `smoke.py`), `scripts/policy.py`, `docs/flows.yaml` (DNS), `INSPECT_NS` in `deploy/verify.sh`, and the
  namespace lists it must be in (`grep -rn 'metadata.name, operator: In'`: Keycloak's ingress, agentgateway's
  discovery, else its routes never resolve).
- **Resources:** requests + limits on every container; fit the namespace quota (`infra/k3s`),
  plus one rolling-update surge pod.
  `docs/architecture.md` tables regenerate from the render.
- **Pins:** exact chart versions and image tags; read that version's docs first.
- **Network:** namespaces are default-deny. Ship the allows the component needs (both sides of
  cross-namespace traffic, DNS is given) and a smoke denial for what it must not reach. Internet
  egress: `ipBlock` public ranges on 443 only. Add each new flow to `docs/flows.yaml` (`check.sh` computes it
  from the policies; a pod a controller creates goes under `pods` there).
- **Security context:** non-root, no escalation, drop ALL, read-only root FS where possible,
  own ServiceAccount, least-privilege RBAC.
- **Secrets:** referenced by name, listed in the README and in `deploy/owner_secrets.py` (it creates them on a new
  install; `check.sh` fails without it), created by the owner; `check-secret.sh` names the missing one. New owner value for manifests → key in ConfigMap
  `flux-system/lab-settings` (`postBuild.substituteFrom`; write literal `${…}` as `$${…}`).
- **Shared fake Secret** (two components' e2e): `kubectl create` it if missing in install.sh;
  server-side applying `stringData` from two field managers always conflicts.

## Our images

- `ghcr.io/xmunozdev/<name>:<tag>@<digest>`, pinned in the component's manifests. Workflow `<name>-image` pushes the tag from `main`,
  never over an existing one, then opens the PR that pins the digest (Secret `PIN_TOKEN`: its job names GitHub environment `pin`; without the Secret, pin by hand from the job summary).
- Changing what the image holds (`app/`, baked-in data; hub-portal's holds `platform/catalog/*.py`): bump the tag and drop the digest, or the VM keeps the old image.
- Automerge's merges start no `push` workflow, so it dispatches the image workflow: change both path lists together. A lost
  dispatch: run the workflow on `main` by hand, no new tag.
- The GHCR package must be public (no pull Secret), else `ImagePullBackOff` and the Kustomization is not Ready.

## Flux

- Add `- ../../../<component>/flux` to `clusters/vm/components/kustomization.yaml`.
- Top-level Kustomization: `dependsOn` = `deps` (by Flux name), `deletionPolicy: Orphan`,
  `timeout`, and `wait: true` (+ `healthCheckExprs` for kinds kstatus can't read) or
  `wait: false` with explicit `healthChecks` when a controller creates workloads at runtime.
- Charts: `flux/release/` = `../../manifests` + OCIRepository `<name>-chart` at the pin +
  HelmRelease (`releaseName`/`targetNamespace`/`storageNamespace` from `chart.env`, rollback
  remediation, drift detection on, values from a generated ConfigMap with
  `substitute: disabled`).
- Namespaces, CRDs, PVCs: `kustomize.toolkit.fluxcd.io/prune: disabled`.
- e2e overlay changes only the source kind (`OCIRepository lab`), plus `spec.patches` for chart
  mirrors, stand-in endpoints and the e2e issuer; differences from the VM go there.
- No object of a listed component's `e2e/` (stand-ins, fake Secrets, smoke helpers) may be in
  the VM build: `flux_check.py` fails on one.
- Renaming a component takes two deployed PRs: first its objects (their Kustomization prunes the old names), then the
  folder and Kustomization, with no object renamed: `Orphan` would leave the old object unmanaged. Merge the second
  only when `vm-smoke` is green on the first.
- To remove a component's objects, empty its path (`resources: []`), don't delete the folder.
