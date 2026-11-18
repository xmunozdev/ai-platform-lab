# ADR 0008: Push deploy over SSH from GitHub Actions

**Status:** Superseded by ADR 0021 · 2026-11-07

Merges were deployed by Actions over SSH (forced-command key, `helm --atomic`, smoke on the VM,
rollback). Replaced by Flux pull: no inbound credential, drift detection.

**Enterprise:** push pipelines with scoped identities are common; GitOps is the next step.
