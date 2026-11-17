# ADR 0009: Test on a throwaway k3s cluster before merge

- **Status:** Accepted
- **Date:** 2026-11-07
- **Phase:** 1+

## Context
Claude builds in cloud sessions with no access to the VM. Changes must be proven before they
auto-merge and deploy (ADR 0008).

## Decision
Three layers, mirroring habit-quest's lint → e2e → deploy check:
1. **Static** (session + CI): yamllint, `helm template`, kubeconform, a policy check (limits on
   every container, pinned images and charts), gitleaks.
2. **Throwaway cluster** (session + CI): `scripts/e2e.sh` starts k3s in Docker (k3d) with the
   same k3s version as the VM, deploys the changed components, their dependents and deps, smokes
   only the changed ones (not their dependents since 2026-11-17: a full run took 19 min), tears
   down. A nightly `e2e.sh --all` on `main` smokes everything and opens a `fix:` issue if red
   (#94). Stand-ins for external services: a mock OpenAI-style server (can return 429), a local
   trace receiver. Keycloak runs for real.
3. **Real VM** after merge: deploy smoke check (ADR 0008).

**Amendment (2026-11-16):** layer 3 is now Flux health only; nothing smoke-tests the VM (ADR 0022).

Measured in a cloud session on 2026-11-07, nothing cached: tools 4 s, k3s image 6 s, cluster
7 s, system pods 24 s, Keycloak 26.4 Ready (pull included) 21 s, teardown 2 s. LimitRange
defaults and NetworkPolicy default-deny behaved as on a real cluster.

The cloud sandbox needs three workarounds, enabled by `e2e.sh` only when it detects it:
cgroup v1 (`--kubelet-arg=fail-cgroupv1=false`), the egress proxy's CA mounted into the node,
and containerd `restrict_oom_score_adj = true` (the sandbox can't lower `oom_score_adj`).
The VM and GitHub runners use cgroup v2 and need none of them.

## Consequences
- Every PR is proven on a real k3s before merge, in about a minute of cluster time.
- Resource numbers from the sandbox are not reliable; size limits from `kubectl top` on the VM.
- Real providers, Atlassian, Grafana Cloud and the laptop are only checked after deploy or by
  the owner (`human-task`).

## Enterprise takeaway
Ephemeral environments per change plus contract stand-ins for SaaS dependencies: the same
pattern as preview environments in an enterprise platform pipeline.
