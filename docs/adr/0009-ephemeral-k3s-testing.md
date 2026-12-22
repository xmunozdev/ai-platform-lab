# ADR 0009: Test on a throwaway k3s cluster before merge

**Status:** Accepted · 2026-11-07 (VM layer amended by ADR 0022)

**Context:** Claude has no VM access; changes must be proven before they auto-merge.

**Decision:**
1. Static checks (`scripts/check.sh`): render, kubeconform, `policy.py`, gitleaks.
2. `scripts/e2e.sh`: k3d with the VM's k3s version; installs changed components + deps +
   dependents, smokes the changed ones; stand-ins for SaaS (mock LLM with 429s, trace
   receiver); Keycloak runs for real. Nightly `--all` smokes everything at the
   core tier, weekly `--full` at the full tier.
3. VM: Flux health only (ADR 0022).

Cloud sandbox workarounds (auto-detected by `e2e.sh`): cgroup v1, proxy CA in the node,
`restrict_oom_score_adj`.

**Consequences:** every PR runs on real k3s (~1 min of cluster time). Sandbox resource numbers
are unreliable: size from the VM. SaaS behaviour is only checked by the owner.

**Enterprise:** ephemeral environments per change plus contract stand-ins for SaaS.
