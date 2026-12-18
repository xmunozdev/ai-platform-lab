# clusters/vm: the VM's Flux root

- `sync.yaml`: GitRepository `lab` (`main` over SSH, Secret `lab-git`, 1m) and Kustomization
  `flux-system` (Flux itself + this folder).
- `lab-root.yaml`: Kustomization `lab-root` → `components/`, one `- ../../../<component>/flux`
  line per component. `check.sh` fails if a component is missing.
- Owner values come from ConfigMap `flux-system/lab-settings` (not in Git; keys `cloudId`, `PENPOT_TEAM_ID`).
- Removing a line orphans the objects (`deletionPolicy: Orphan`); nothing is deleted.

Rules enforced by `scripts/lib/flux_check.py`; contract in the `k8s-component` skill → Flux.
