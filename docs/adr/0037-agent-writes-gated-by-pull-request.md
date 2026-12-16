# ADR 0037: A coding agent writes as the user, only through pull requests

**Status:** Accepted · 2026-12-16 (narrows ADR 0003's read-only rule for one server)

**Context:** contoso-coder should change code, not just read it. A model can be prompt-injected,
so what it may write must be limited by the gateway, not by its prompt.

**Decision:** contoso-coder writes to GitHub with the user's own linked token (per-user OAuth, so
GitHub's audit shows the user and the user's own repo access applies). The catalog allows only four
write tools (`create_branch`, `create_or_update_file`, `push_files`, `create_pull_request`), only on
a `linkedAccount` server, only for that agent. An MCP guardrail rejects any write whose branch
doesn't start with `coder/` and any write under `.github/` (a workflow on a `coder/` branch would
run with the repo's secrets and token and could push to main); merge, delete and settings tools
are never listed or callable. The GitHub App is never granted Workflows. The
human gate is the pull request review. Rejected: a bot account for the agent (writes no longer
traceable to a user, one token reaching every repo).

**Consequences:** the agent can still open a PR in any repo the user and the GitHub App reach, and
can overwrite any `coder/` branch, a person's included; a repo whose default or release branch is
named `coder/…` is not protected by the guard. Branch protection on the default branch stays the repo
owner's job. The App needs Contents and Pull requests write.

**Enterprise:** Copilot coding agent style: agents push to their own branch, humans merge.
Enforce at the gateway (APIM policy on tool arguments), not in the agent.
