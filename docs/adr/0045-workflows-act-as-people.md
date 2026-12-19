# ADR 0045: Workflows act as people; only timers use the runner's identity

**Status:** Accepted · 2026-12-19 (amends ADR 0042)

**Context:** a Keycloak client per workflow, each signed in with the runner pod's service-account token,
can't work: Keycloak finds a federated client by issuer and subject only, so clients can't share one
subject (Entra's federated credentials have the same rule). It would also mean an IdP change per workflow.

**Decision:** a chat run acts as the user (OBO). The steps after an approval act as the approver: the
runner exchanges the token of their `approve` call, so the write is the approver's, checked by the
same gateway rules, and the audit names requester and approver. Timer and webhook runs act as the
runner's own client `workflows`, with one fixed realm role `workflow-runner`; the gateway allows it the
union of the tools those workflows' steps call, and the steps, fixed in Git, limit each workflow.
Rejected: a client per workflow (above); keeping the requester's refresh token through the wait
(consent, long-lived secrets, and the requester lacks the right anyway).

**Consequences:** a new workflow never changes the realm. Writes after an approval need a tool the
approver may call (`book_absence` is a manager tool for direct reports). Timer runs share one budget
and one `sub`; the run history names the workflow. Granting the runner a tool is a catalog change.

**Enterprise:** Power Automate / Copilot Studio approvals acting as the approver; one managed identity
per automation host (Logic Apps), not per flow.
