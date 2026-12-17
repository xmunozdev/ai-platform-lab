"""Guard webhook for lab-gateway (agentgateway promptGuard webhook, request phase).

POST /request {"body": {"messages": [{"role", "content"}]}} -> Mask with the same messages, personal
email addresses replaced by <EMAIL>, or Pass. Work addresses (ALLOWED_DOMAINS) stay, so answers can
still name people. The gateway sends every message, tool results included, and patches the masked
text back in place. Message text is never logged.
"""
import json, os, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED = {d.strip().lower() for d in os.environ.get("ALLOWED_DOMAINS", "").split(",") if d.strip()}
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
MAX_BODY = 1 << 20


def mask(text):
    return EMAIL.sub(lambda m: m.group(0) if m.group(1).lower() in ALLOWED else "<EMAIL>", text)


def guard(doc):
    msgs = doc["body"]["messages"]
    out = [{**m, "content": mask(m["content"])} if isinstance(m.get("content"), str) else m for m in msgs]
    if out == msgs:
        return {"action": {"reason": "no personal email"}}
    return {"action": {"body": {"messages": out}, "reason": "personal email masked"}}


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
            self.reply(200, guard(json.loads(self.rfile.read(n))))
        except (ValueError, KeyError, TypeError):
            self.reply(400, {})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
