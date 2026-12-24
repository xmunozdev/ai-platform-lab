# ADR 0047: Authorization changes wait for the owner

**Status:** Accepted · 2026-12-21 (amends ADR 0023)

**Context:** ADR 0023 let all infra merge on green CI. Rules see whether a NetworkPolicy is wide open, not whether a
role should have a tool: an agent's PR could widen its own access and deploy it.

**Decision:** these also need `human-approved`: `catalog/roles.yaml`, `catalog/mcp/`, every component's
`manifests/network-policies.yaml`, `infra/k3s/manifests/`, realm `contoso`, the guardrail rules and the MCP tool
allowlist. The list is `scripts/lib/guarded.sh`; the guard reads it from the PR's base, so a PR can't shorten it for
itself. The guard workflow does run from the PR, so Automerge, which runs from `main`, checks the list and the label again
and leaves every PR that changes `.github/` for the owner to merge. The ruleset `main` requires
a PR with green `check`, `e2e` and `guard`: the portal's and Actions' tokens can't skip it. The owner, and any token acting
as the owner, can bypass it on a PR. The label counts
only when its event shows the owner's login and no GitHub App: Claude's token acts as the owner, but through an app.
It can't tell the owner from a personal token of theirs. Three exist, and agents get none of them: Actions' `PIN_TOKEN`
(a same-repository PR's workflow can read it unless it exists only in GitHub environment `pin`, restricted to `main`), the VM's verify token (Issues write, so it could label a PR;
it runs only `main`'s code) and a `gh` login on the owner's laptop.
Rejected: detecting RBAC changes by content (rules miss intent).

**Consequences:** a new tool, role or hosted agent waits for the owner, from the hub portal too. NetworkPolicies in other
files (a hosted agent's generated manifest) merge on green CI only while they open no new flow: `check` compares them
with `docs/flows.yaml`, which is guarded too. The agent's realm client and allowlist entry wait.

**Enterprise:** two-person rule on IAM changes: CODEOWNERS on role definitions, Entra PIM approvals.
