# ADR 0029: The hub portal changes the platform only by opening PRs

**Status:** Accepted · 2026-12-07 (`main` is now protected by a ruleset: ADR 0047)

**Context:** the owner wants one admin website for the hub: agents, MCP servers and tools, costs,
and changes to them. Git is the only way into the cluster (ADR 0021); kagent's UI and
agentregistry write state directly and have no authz (ADR 0027).

**Decision:** a small in-house portal at `hub.lab.xmunoz.dev`, behind its own oauth2-proxy on
realm `lab-admin` (owner only, TOTP).
- Reads: Agents, ModelConfigs and RemoteMCPServers through a read-only ServiceAccount; the catalog
  files from Git; token use per agent, user and model from Grafana Cloud with a read-only token,
  priced from a price table in Git; its PRs' checks and changed files from GitHub.
- Writes: forms change files and open a PR from a `portal/` branch through a GitHub App installed
  on this repo only (contents + pull requests). No Kubernetes write; the portal only creates new
  `portal/` branches and never updates `main` (enforced in its code: the repo is private on GitHub
  Free, so GitHub doesn't enforce branch protection; accepted by the owner; superseded by the ruleset, ADR 0047).
- Portal PRs automerge once `check`, `e2e` and `guard` are green; guarded paths still wait for
  `human-approved`. The PR body names the portal user.
- Rejected: Backstage (≥ 1 GiB, plugin sprawl on an 8 GB VM); kagent UI or agentregistry as the
  write path (a second way in that Flux would fight).

**Consequences:** a portal change takes a CI run and a Flux sync, not seconds. The portal holds a
GitHub write credential that GitHub would let update `main`: the portal's code and the pod's
isolation are the boundary to watch.
Forms validate with the same rules as `catalog/mcp.py` and `policy.py` before opening a PR.

**Enterprise:** an internal developer portal with GitOps self-service (Backstage scaffolder,
Azure AI Foundry / API Center views over Git-managed config); cost views like APIM token metrics
per subscription.
