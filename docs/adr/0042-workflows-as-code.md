# ADR 0042: Workflows are code in the catalog, run by our own runner

**Status:** Accepted · 2026-12-17 (amends ADR 0027)

**Context:** some work is a fixed sequence with people in it (request → check → approve → act) or must run
unattended (schedule, external event). An agent's loop is the wrong shape: steps, identity and approvals
have to be fixed and reviewable.

**Decision:** a workflow is `catalog/workflows/<name>.yaml`: one trigger (`chat`, `schedule`, `webhook`) and
steps (`agent`, `tool`, `approval`, `if`). A small runner on the hosted-agents runtime runs every step
through lab-gateway: as the user (OBO) for `chat`, as the workflow's own Keycloak client and budget for
`schedule` and `webhook` (HMAC-signed, secret made by the owner). An `approval` step parks the run (state on
a small PVC) until a different person with the step's role approves through the `workflows` MCP server on
`/mcp`; the steps after it run as the workflow's own identity, and the audit record names requester and
approver (no user token is kept). Runs are kept in a run history. The hub portal's builder writes the YAML and opens a PR. Rejected: n8n, Flowise, Langflow
(0.5–1 GB, flows in their database instead of Git, their own login and credentials store).

**Consequences:** every step has the gateway's role rules, budget and audit record. One more pod
(~96 MiB). Steps are fixed in Git, so changing a workflow is a PR; no loops, a step cap per run.
`approval: required` tools (phase 17) reuse the approval step.

**Enterprise:** Copilot Studio agent flows / Power Automate approvals, Foundry workflows, Logic Apps.
