# ADR 0010: VM firewall and read-only debug identity

**Status:** Accepted · 2026-11-07 (deploy user and `lab-deployer` removed by ADR 0021; public
ports by ADR 0016)

**Context:** the VM has a public IP; k3s serves 6443 and 10250 on every interface.

**Decision:** ufw inbound SSH only (+ pod/service networks), fail2ban, key-only SSH. Debugging
uses `lab-inspector` (`view`, no Secrets). The Edge check confirms 6443/10250 are closed.

**Consequences:** the Kubernetes API is reachable only through the owner's SSH tunnel.

**Enterprise:** split platform vs tenant pipelines with short-lived identities; one deploy
identity always collapses to cluster-admin.
