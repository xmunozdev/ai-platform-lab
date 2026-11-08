# ADR 0011: Cluster baseline

- **Status:** Accepted
- **Date:** 2026-11-08
- **Phase:** 1

## Context
One 8 GB VM runs every component. One greedy or privileged pod could take down the whole lab.
Tenants (components) must inherit the guardrails without being able to opt out.

## Options considered
1. Rules in each component only (limits, securityContext): easy to forget, nothing enforces them.
2. A policy engine (Kyverno or Gatekeeper): very flexible, but one more component and its RAM.
3. Built-in admission (LimitRange, ResourceQuota, Pod Security Admission) plus NetworkPolicy: no
   extra pods, less flexible.

## Decision
Option 3, owned by `infra/k3s`:
- **Quotas** on memory and pods per namespace, sized from the RAM budget (`docs/architecture.md`
  §7). They are raised in the PR that adds a component. LimitRange defaults catch containers
  that set no resources. No CPU quota, because CPU is compressible.
- **Pod Security:** `baseline` enforced, `restricted` as warn and audit. Privileged pods are
  rejected; the warnings drive hardening without blocking upstream charts that run as root.
- **Network:** default-deny in every lab namespace, DNS allowed. Each component ships its own
  allows (#8).
- **Human access:** `kubectl` over SSH on the VM; no laptop tunnel (#7, skipped). Read-only by
  default with the `lab-inspector` kubeconfig; k3s's admin `k3s.yaml` is break-glass.

## Consequences
- Every chart needs memory limits that fit its namespace quota.
- The quotas are ceilings, not reservations: they add up to 5.5Gi, more than the ~5Gi left for
  workloads. Sizing each component is the real cap.
- A container that requests more than 256Mi without a limit is rejected.
- `restricted` warnings are noise until components are hardened.

## Enterprise takeaway
This is a landing-zone baseline: per-tenant quotas, a security floor that is enforced, a
stricter level reported first, and deny-by-default networking. Built-in controls come first; a
policy engine (Azure Policy, Gatekeeper) only when the built-in ones can't express a rule.
