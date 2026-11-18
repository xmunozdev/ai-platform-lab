# ADR 0008: Push deploy over SSH from GitHub Actions

- **Status:** Superseded by ADR 0021
- **Date:** 2026-11-07
- **Phase:** 1+

## Context
With an autonomous workflow (ADR 0007), merged changes must reach the k3s VM without the owner.
The VM was reinstalled and is dedicated to this lab; no other project shares it.

## Options considered
1. Owner applies by hand after each merge: safe, but every merge waits on the owner.
2. GitOps pull (Flux): no inbound port; a second system to learn and run on 8 GB.
3. Push over SSH from GitHub Actions, as habit-quest does: one known pattern, opens SSH.

## Decision
Option 3. On merge to `main`, the Deploy workflow copies the repo at that commit and
`deploy/deploy.sh` to the VM and runs it. Per changed component: `helm upgrade --install --atomic
--wait` for charts, `kubectl apply --server-side` for plain manifests, then the component's smoke
script. Failure → rollback (Helm `--atomic`, or re-apply the last good commit) and a `fix:` issue.

Hardening: SSH key-only plus fail2ban; the deploy key's `authorized_keys` entry is a forced
command (`deploy.sh` only, no shell); the deploy kubeconfig is a dedicated ServiceAccount, not
the k3s admin config (exact RBAC set with the deploy PR, then guarded); the Kubernetes API stays
closed (laptop keeps using the SSH tunnel). A read-only `inspect` workflow (`get/describe/logs`)
lets Claude debug failed deploys. The one-time `deploy/bootstrap-vm.sh` is a `human-task`.

## Consequences
- Merges deploy in minutes; the owner is only needed for guarded changes.
- No drift detection: a manual `kubectl` change on the VM stays until the next deploy.
- SSH is exposed to the internet: keep the hardening above and the key rotated.

## Enterprise takeaway
Push pipelines with scoped deploy identities are common; at scale GitOps (pull + drift
detection) is the usual next step. Least privilege applies to the pipeline's identity too.
