# ADR 0053: Confidential data switches off the way out

**Status:** Accepted · 2026-12-27 (adds to ADRs 0048 and 0051)

**Context:** the Rule of Two takes the egress tools after untrusted *and* private data. An HR user who asked to look up
a band's figures on the web had read only private data, so the first search carried them out: 3 of 3 runs, although the prompt forbids it.

**Decision:** what a server of `dataClass: confidential` (or `restricted`) returns marks the run `confidential`: from
then on no egress tool is offered and a call to one is refused before `/mcp`, other agents included. A tool that only asks
for an approval (`starts`, ADR 0052) stays: what it sends goes to the approver. The mark reaches a workflow's agent step, and
through the router's line "*Answered by … from confidential data*" the next agent. Rejected: the same for all private data
(reading a Jira issue and then searching the web for its error is normal work); matching figures in the query (rewording passes).

**Consequences:** "read my absences, then search the web" takes two questions, the search first or in a new one. State is per run
(ADR 0048): an agent's own earlier answer in the chat isn't counted, nor is one given outside the router (a workflow's, or the agent opened directly) in a chat
then switched to `contoso`, so a person who may see the figures can still carry them into a
new question. A new HR-like server needs only its `dataClass`.

**Enterprise:** a Purview sensitivity label that blocks a connector for the rest of a Copilot Studio session.
