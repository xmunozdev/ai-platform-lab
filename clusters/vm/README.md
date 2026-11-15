# clusters/vm: the VM's Flux root

What Flux applies on the VM (ADR 0021, #136). `platform/flux/install.sh` applies it on each VM
deploy, with the deploy key it generates (#137). Once the owner adds that key in GitHub, Flux
reconciles `main` here too.

| File | Object | What it does |
|---|---|---|
| `sync.yaml` | GitRepository `lab` | `main` over SSH, Secret `lab-git` (read-only deploy key), every 1m |
| `sync.yaml` | Kustomization `flux-system` | this folder: Flux itself (`../../platform/flux/manifests`) + these objects |
| `lab-root.yaml` | Kustomization `lab-root` | `components/`: one line per Flux-managed component |
| `components/kustomization.yaml` | — | one `- ../../../<component>/flux` line per Flux-managed component: `infra/k3s`, `agentgateway-crds`, `cert-manager` (#138); `observability`, `agentgateway`, `rovo-mcp` (#139); #140-#141 add the rest |

`scripts/check.sh` builds this folder and validates it with kubeconform and the vendored Flux
CRD schemas. `scripts/lib/flux_check.py` walks every Kustomization path from here:

- a component's top-level `dependsOn` must equal its `deps`, and no other object may have one;
- every Namespace and CRD must carry `prune: disabled`;
- chart sources must equal the chart pins;
- a top-level Kustomization has `wait: true`, or `wait: false` with `healthChecks`;
- with `postBuild`, substitution changes only the `${var}`s (literal ones are written `$${…}`).

Owner values Flux writes into manifests come from ConfigMap `lab-settings` in `flux-system`,
created by the owner (#152; keys: `cloudId`). It is not in Git.

Removing a line orphans that component's objects (`deletionPolicy: Orphan`): nothing is deleted. Changes here are guarded (`needs-human`). The contract for components is in the
`k8s-component` skill, section "Flux".
