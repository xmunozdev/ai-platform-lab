"""Guard webhook for lab-gateway (agentgateway promptGuard webhook, request phase).

POST /request {"body": {"messages": [{"role", "content"}]}} -> Mask with the same messages, or Pass:
- a tool result (role tool) matching a rule in rules.yaml is replaced by PLACEHOLDER, so the run goes on
  without the injected text; user messages are never withheld;
- personal email addresses become <EMAIL>; work addresses (ALLOWED_DOMAINS) stay, so answers can
  still name people.
The gateway sends every message, tool results included, and patches the masked text back in place.
Each withheld result is one JSON line on stdout (caller sub, tool, rule); message text is never logged.
The gateway adds headers x-caller-sub (jwt.sub) and x-tool-names (JSON list of the conversation's
tool-call names, in order: the k-th tool message answers the k-th name).
"""
import json, os, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLACEHOLDER = "[withheld: possible prompt injection]"
RULES_FILE = os.environ.get("RULES_FILE", "/etc/guardrails/rules.yaml")
ALLOWED = {d.strip().lower() for d in os.environ.get("ALLOWED_DOMAINS", "").split(",") if d.strip()}
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
MAX_BODY = 1 << 20


def load_rules(path):
    """[(name, compiled)] from rules.yaml: `- name: x` then `pattern: '...'`."""
    rules, name = [], None
    for line in open(path, encoding="utf-8"):
        if m := re.match(r"\s*-\s*name:\s*(\S+)\s*$", line):
            name = m.group(1)
        elif (m := re.match(r"\s*pattern:\s*'(.*)'\s*$", line)) and name:
            rules.append((name, re.compile(m.group(1).replace("''", "'"))))
            name = None
    return rules


RULES = load_rules(RULES_FILE)
assert RULES, "no rules parsed from " + RULES_FILE  # crashloop: the gateway then fails closed


def injection(text):
    return next((name for name, rx in RULES if rx.search(text)), None)


def tool_names(header):
    try:
        names = json.loads(header or "[]")
    except ValueError:
        return []
    return [n for group in names for n in (group if isinstance(group, list) else [group]) if isinstance(n, str)]


def mask(text):
    return EMAIL.sub(lambda m: m.group(0) if m.group(1).lower() in ALLOWED else "<EMAIL>", text)


def guard(doc, sub="", names=()):
    msgs = doc["body"]["messages"]
    out, k = [], 0
    for m in msgs:
        text = m.get("content")
        if not isinstance(text, str):
            out.append(m)
            k += m.get("role") in ("tool", "function")
            continue
        if m.get("role") in ("tool", "function"):
            rule = injection(text)
            if rule:
                text = PLACEHOLDER
                print(json.dumps({"event": "tool_result_withheld", "sub": sub, "tool": names[k] if k < len(names) else "",
                                  "rule": rule, "withheld": True}), flush=True)
            k += 1
        out.append({**m, "content": mask(text)})
    if out == msgs:
        return {"action": {"reason": "nothing to mask"}}
    return {"action": {"body": {"messages": out}, "reason": "masked"}}


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, doc):
        data = json.dumps(doc).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200 if self.path == "/healthz" else 404, {})

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        if self.path != "/request" or n > MAX_BODY:
            return self.reply(404 if self.path != "/request" else 413, {})
        try:
            self.reply(200, guard(json.loads(self.rfile.read(n)), self.headers.get("x-caller-sub", ""),
                                  tool_names(self.headers.get("x-tool-names"))))
        except (ValueError, KeyError, TypeError):
            self.reply(400, {})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
