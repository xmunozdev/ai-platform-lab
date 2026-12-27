# ADR 0051: A router hands the conversation to one agent

**Status:** Accepted · 2026-12-27 (amends ADR 0041, which left routing by intent open)

**Context:** people shouldn't need to know which agent to open. Sub-agents (ADR 0041) are tools of one agent,
see one question only and go one level deep, so they don't make a front door.

**Decision:** an agent file with `router: true` runs `router.py`: no tools, one small-model call that picks among
the agents whose file has a `when` line **and** whose `groups` the user's token holds, or asks one question. The
picked agent gets the whole conversation as an ordinary model call on lab-gateway with the user's token, so its own
access rule, tools, budget and audit apply. The answer names the agent, which is also how the next turn knows who
answered last. No agent or workflow may name a router. Rejected: the router as an agent with `ask_` tools (two
models rewrite every answer, two levels); keywords (Spanish and English, follow-ups).

**Consequences:** each request costs one more small call, none when one agent is left. A wrong pick is a worse
answer, never more access. An agent now reads what another answered earlier in the chat: HR rows reach contoso-coder, which can
search and fetch the web and push `coder/` branches. So a run that follows another agent's answer starts as having read
private data (ADR 0048): the first web page or other untrusted result takes its web and write tools away, and more
research needs a new chat. If the other run read confidential data, such as those HR rows, they are off from the start (ADR 0053).

**Enterprise:** Copilot Studio's generative orchestration; Microsoft Agent Framework's handoff pattern.
