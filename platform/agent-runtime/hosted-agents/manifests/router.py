"""The router (ADR 0051): an OpenAI-style /v1/chat/completions, model AGENT_NAME, that hands each request to one
hosted agent. It reuses agent.py for the token exchange, the model call and the HTTP and SSE answers.

The caller's token is exchanged for their `aud: lab-gateway` token. The agents they may call (catalog.json `routes`:
their `groups` against the token's) are the only ones the model hears of; with one left, no model is asked. The model
picks through the tool `hand_to`, or asks the person one short question. The chosen agent gets the whole conversation
through lab-gateway with the user's token, so its own access rule, tools, budget and audit apply; its answer comes back
under a line naming it, which also tells the next turn who answered last. The line isn't trusted: it only picks among
the agents the person may call anyway. The router calls no tool: /mcp lists it none.
"""
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402
from agent import Forbidden, Upstream  # noqa: E402

CONFIDENTIAL = " from confidential data"  # in the line naming the agent: its run read some, so the next agent's starts as having read it (ADR 0053)
MARK = re.compile(r"\s*\*Answered by ([a-z0-9-]+)(" + CONFIDENTIAL + r")?\*\s*")
# What the model reads of the conversation, in characters: free models allow about 8K tokens a minute (ADR 0013).
TURNS, TURN_MAX, LAST_MAX, QUESTION_MAX = 10, 600, 4000, 600


def load_catalog(path):
    with open(path) as f:
        c = json.load(f)
    return c["prompt"], c["routes"]


def turns(messages):
    """[(role, text, the agent that gave it or "", whether from confidential data)] of the conversation, without the router's own line."""
    out = []
    for m in messages if isinstance(messages, list) else []:
        text = agent.text_of(m.get("content")) if isinstance(m, dict) and m.get("role") in ("system", "user", "assistant") else None
        if not isinstance(text, str) or not text:
            continue
        mark = MARK.match(text) if m["role"] == "assistant" else None
        out.append((m["role"], text[mark.end():] if mark else text, mark[1] if mark else "", bool(mark and mark[2])))
    return out


def cut(text, most):
    """The start and the end of a long text: a question often follows what was pasted."""
    return text if len(text) <= most else f"{text[:most // 2]} … {text[-most // 2:]}"


def hand_to(names):
    return {"type": "function", "function": {
        "name": "hand_to", "description": "Hand the conversation to the agent that answers the last message.",
        "parameters": {"type": "object", "properties": {"agent": {"type": "string", "enum": sorted(names)}}, "required": ["agent"]}}}


def choose(token, prompt, said, routes, post=agent.http):
    """(the agent, "", usage), or ("", a question for the person, usage)."""
    last = next((by for _, _, by, _ in reversed(said) if by in routes), "")
    system = f"{prompt.strip()}\n\nAgents:\n" + "\n".join(f"- {n}: {when}" for n, when in sorted(routes.items()))
    if last:
        system += f"\n\nThe last answer came from {last}."
    recent = [t for t in said if t[0] != "system"][-TURNS:]
    talk = "\n\n".join(f"{'User' if role == 'user' else by or 'Assistant'}: "
                       + cut(agent.TOOL_ENTRY.sub("", text).strip(), LAST_MAX if i == len(recent) else TURN_MAX)
                       for i, (role, text, by, _) in enumerate(recent, 1))
    msg, usage = agent.model(token, [{"role": "system", "content": system}, {"role": "user", "content": talk}], [hand_to(routes)], post)
    calls, text = msg.get("tool_calls") or [], (msg.get("content") or "").strip()
    for c in calls:
        try:
            pick = json.loads(c["function"]["arguments"])["agent"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(pick, str) and pick in routes:
            return pick, "", usage
    if text.strip("`*\". ") in routes:  # named in words instead of a call
        return text.strip("`*\". "), "", usage
    if text and not calls:
        return "", text[:QUESTION_MAX], usage
    return (last, "", usage) if last else ("", f"Which agent should answer: {' or '.join(sorted(routes))}?", usage)


def events(name, body, headers):
    """The JSON chunks of the agent's streamed answer; cut short or refused → Upstream (the router's own answer has begun)."""
    req = urllib.request.Request(agent.GATEWAY + "/v1/chat/completions", method="POST", headers=headers,
                                 data=json.dumps({**body, "model": name, "stream": True}).encode())
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            for line in r:
                if not line.startswith(b"data:"):
                    continue
                if line[5:].strip() == b"[DONE]":
                    return
                yield json.loads(line[5:])
    except urllib.error.HTTPError as e:
        raise Upstream(f"{name} answered {e.code}") from None
    except (OSError, http.client.HTTPException) as e:
        raise Upstream(f"{name}: {e.__class__.__name__}") from None
    raise Upstream(f"{name}: the answer was cut short")


def route(user_token, messages, catalog, post=agent.http, started=None, calling=None, step=None, agent_tools=None,
          agent_reads=None, seen=None, display="", stream=events):
    """agent.run for a router. calling(title, {}) also runs for each chunk of the agent's answer, so a long run
    keeps the caller's stream alive and the web chat shows the agent's steps."""
    prompt, routes = catalog
    token = agent.exchange(user_token, post)
    groups = set(agent.claims(token).get("groups") or [])
    mine = {n: r["when"] for n, r in routes.items() if groups & set(r["groups"])}
    if not mine:
        raise Forbidden("no agent is open to your account")
    if started:
        started()
    tell, said, usage = calling or (lambda title, args: None), turns(messages), {}
    name = next(iter(mine))
    if len(mine) > 1:
        tell("Choosing an agent", {})
        name, question, usage = choose(token, prompt, said, mine, post)
        if not name:
            return question, [], usage
    tell(f"Asking {name}", {})
    others = [confidential for _, _, by, confidential in said if by and by != name]
    if others:  # another agent's answer may hold private data (ADR 0048)
        agent_reads = [*(agent_reads if isinstance(agent_reads, list) else []), "private", *(["confidential"] if any(others) else [])]
    body = {"messages": [{"role": role, "content": text} for role, text, _, _ in said],
            **{k: v for k, v in (("agent_tools", agent_tools), ("agent_reads", agent_reads)) if v is not None}}
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json",
               **({agent.DISPLAY_HEADER: display} if display else {})}
    answer, read = [], seen if seen is not None else set()
    for chunk in stream(name, body, headers):
        answer += [(c.get("delta") or {}).get("content") or "" for c in chunk.get("choices") or []]
        read |= set(chunk.get("agent_reads") or [])
        status = (chunk.get("event") or {}).get("data") or {}
        if not status.get("done"):
            tell(str(status.get("description") or "Thinking").rstrip("…"), {})
    return f"*Answered by {name}{CONFIDENTIAL if 'confidential' in read else ''}*\n\n{''.join(answer)}", [], usage


class Handler(agent.Handler):
    def run(self, *args, **kw):
        return route(*args, display="web" if self.headers.get(agent.DISPLAY_HEADER) == "web" else "", **kw)


def main():
    Handler.catalog = load_catalog(os.environ.get("CATALOG", "/etc/agent/catalog.json"))
    agent.ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()


if __name__ == "__main__":
    main()
