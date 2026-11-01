# ADR 0005: WSL2 on the laptop, k3s on the VM

- **Status:** Accepted
- **Date:** 2026-11-01
- **Phase:** 0 / 1

## Context
Laptop is Windows; VM is Linux with 8 GB. kagent and the gateway's documented paths assume Kubernetes.

## Options considered
1. Native Windows tooling + Docker Compose on the VM: simplest; diverges from Kubernetes docs.
2. WSL2 + k3s: same Linux toolchain on both sides; Kubernetes skills transfer to work.

## Decision
Option 2. Repo lives in the WSL Linux filesystem; `.wslconfig` caps WSL memory.

## Consequences
- k3s uses ~1–1.5 GB → strict pod limits.
- Keep the repo out of `/mnt/c` (slow I/O). Force LF line endings.
- WSL clock drift after sleep can break OAuth → restart WSL if logins fail.

## Enterprise takeaway
The hub will likely run gateway/MCP servers/agents on Kubernetes or a managed equivalent.
