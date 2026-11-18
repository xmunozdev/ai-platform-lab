# ADR 0005: WSL2 on the laptop, k3s on the VM

**Status:** Accepted · 2026-11-01

**Decision:** same Linux toolchain on both sides; Kubernetes so product docs and skills apply.
Rejected Docker Compose (diverges from the docs).

**Consequences:** k3s uses ~1–1.5 GB → strict limits. Repo in the WSL filesystem, not `/mnt/c`;
LF endings. WSL clock drift after sleep can break OAuth: restart WSL.

**Enterprise:** the hub will run gateway, MCP servers and agents on Kubernetes or equivalent.
