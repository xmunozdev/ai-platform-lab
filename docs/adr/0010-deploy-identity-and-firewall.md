# ADR 0010: Deploy identity, SSH entry point and VM firewall

- **Status:** Accepted (refines ADR 0008; "inbound only SSH" amended by ADR 0016; deploy user,
  key, ssh-entry and `lab-deployer` removed by ADR 0021, #146; firewall and `lab-inspector` stay)
- **Date:** 2026-11-07
- **Phase:** 1+

## Context
ADR 0008 left the deploy identity's exact rights for the deploy PR. The VM has a public IP, and
k3s serves its API (6443) and the kubelet (10250) on every interface by default.

## Options considered
1. Namespace-scoped deployer (`admin` in the five lab namespaces): charts we plan (agentgateway,
   kagent) ship CRDs and ClusterRoles, and RBAC escalation rules forbid creating ClusterRoles with
   rights the deployer lacks, so it would fail on the first real component.
2. Two identities (platform vs namespaces) on one VM: both tokens readable by the same user,
   so the split is only on paper.
3. One `lab-deployer` ServiceAccount bound to `cluster-admin`, with the real controls around it.

## Decision
Option 3, with these controls:
- **Only merged code runs.** The deploy key's `authorized_keys` line is
  `restrict,command=<root-owned ssh-entry>`: no shell, no forwarding, no PTY; only
  `deploy <sha>` (tarball on stdin), `inspect <namespace>`, `status`. The deploy user can't edit
  the entry point.
- **Risky changes need the owner.** `guard` blocks NetworkPolicies, ClusterRole(Binding)s, CRDs,
  `infra/`, `deploy/` until `human-approved`.
- **Read-only debugging** uses `lab-inspector` (`view`, no Secrets, plus nodes and metrics).
- **No public API.** ufw: inbound only SSH plus the pod/service networks (k3s docs); fail2ban.
  Every Deploy run checks from the internet that 6443 and 10250 are closed.

## Consequences
- A malicious merged commit could do anything in the cluster; review + guard are the gate.
- Rollback re-applies the previous release; objects added by a failed release aren't pruned.
- The SA token is long-lived; rotate by deleting `lab-deployer-token` and re-running bootstrap.

## Enterprise takeaway
In a real platform, split pipelines: a platform pipeline (CRDs, cluster RBAC) owned by the
platform team, and tenant pipelines limited to their namespaces, each with short-lived
(workload identity) credentials. The lab shows why: one identity collapses to cluster-admin.
