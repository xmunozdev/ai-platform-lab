# ADR 0052: An agent asks for approval by starting a workflow

**Status:** Accepted · 2026-12-27 (extends ADRs 0042 and 0045)

**Context:** agents could only read, or write where a person reviews later (pull requests). Booking leave from a chat needs
someone else's yes before anything happens, and an agent's run can't wait for days.

**Decision:** a tool of the `workflows` MCP server with `starts: <workflow>` parks a run of that chat workflow, whose first
step must be an approval. The first is `request_leave(start, end)`, for contoso-assistant. The requester is the token's: an
argument naming anyone is refused. The approver decides in Approvals, and the steps after it run as them (ADR 0045). An
agent gets the tool by listing it; the generator refuses an agent `approve` or `reject`. The tool is `egress`, so a run the
Rule of Two locked can't ask either (ADR 0048). Rejected: `approval: required` on the write tool itself (the gateway would
hold calls, and who approves, the text and the arguments the platform fills in would need a second format next to
workflows); resuming the agent after the approval (its token and context would have to be kept).

**Consequences:** another action that needs approval is a workflow file and a tool entry, no new code. The agent doesn't
learn the outcome by itself. A planted text could make an agent file a request in the reader's name: a person sees it first.

**Enterprise:** Copilot Studio agents calling a Power Automate flow with an approval action.
