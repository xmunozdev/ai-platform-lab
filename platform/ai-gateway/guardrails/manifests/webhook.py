"""Guard webhook for lab-gateway (agentgateway promptGuard webhook, request phase).

POST /request {"body": {"messages": [{"role", "content"}]}} -> Mask with the same messages, or Pass:
- a tool result (role tool) matching a rule in rules.yaml is replaced by PLACEHOLDER, so the run goes on
  without the injected text; user messages are never withheld;
- a secret in a tool result (a key in a `.env`) becomes <SECRET>, its name and the other lines stay;
- personal email addresses become <EMAIL>; work addresses (ALLOWED_DOMAINS) stay, so answers can
  still name people.
The gateway sends every message, tool results included, and patches the masked text back in place.
Each withheld result is one JSON line on stdout (caller sub, tool, rule); message text is never logged.
The gateway adds headers x-caller-sub (jwt.sub) and x-tool-names (JSON list of the conversation's
tool-call names, in order: the k-th tool message answers the k-th name).
"""
import decimal, json, os, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLACEHOLDER = "[withheld: possible prompt injection]"
RULES_FILE = os.environ.get("RULES_FILE", "/etc/guardrails/rules.yaml")
ALLOWED = {d.strip().lower() for d in os.environ.get("ALLOWED_DOMAINS", "").split(",") if d.strip()}
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])((?:(?<=\\)(?:[bfnrt]|u[0-9a-fA-F]{4}))?+)[A-Za-z0-9._%+-]{1,64}@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")  # in JSON a newline is \n and é can be \u00e9: no part of the address
MAX_BODY = 1 << 20
MAX_NODES = 20_000  # objects and lists of a JSON result: the pod has 64Mi
PARSING = threading.RLock()  # one JSON result at a time, for the same reason
HALF_CHARACTER = re.compile("[\ud800-\udfff]")  # of a cut emoji: the gateway refuses it unescaped
# Secrets in tool results. JSON is read as JSON (hide_secrets); these patterns are for the text in it and for any other text. Each is
# linear in the text: no two parts next to each other can match the same character.
KEY_BEGIN = re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
KEY_END = re.compile(r"-----END [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
KEY_BODY = re.compile(r"[A-Za-z0-9+/=]{40,}")
KEY_MAX = 16_000
SHAPES = re.compile(  # GitHub, GitLab, AWS, Google, Slack, Hugging Face, npm, Stripe, model providers, JWTs
    r"(?:(?<![\w-])|(?<=\\[nrt]))(?:gh[opsur]_[A-Za-z0-9]{20,255}|github_pat_\w{20,255}|glpat-[\w-]{16,255}|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|AIza[\w-]{30,60}|xox[abeoprs]-[A-Za-z0-9-]{10,255}|hf_[A-Za-z0-9]{20,255}|gsk_[A-Za-z0-9]{20,255}|npm_[A-Za-z0-9]{30,255}"
    r"|[rs]k_(?:live|test)_[A-Za-z0-9]{10,255}|sk-(?=[A-Za-z_-]{0,60}[0-9])[\w-]{20,255}|eyJ[\w-]{8,4096}\.eyJ[\w-]{8,8192}\.[\w-]{8,4096})")
URL_PASSWORD = re.compile(r"(://[^\s:/@\\?#,\"']{0,64}:)(?![${<])[^\s/@\\?#,\"']{1,128}(?=@)")
BEARER = re.compile(r"(?i)(authorization(?:\\?[\"'])?[ \t]{0,3}[:=][ \t]{0,3}(?:\\?[\"'])?(?:bearer|basic|token)[ \t]{1,3})[A-Za-z0-9+/_.~=-]{8,4096}")
# A quoted value, up to its own quote, or a bare one. A quote with nothing of a value after it closes an earlier one: "TOKEN=" + x.
VALUE = r"""(?:(?P<quote>\\?["'`])(?![\s,;:.+)\]}])(?P<quoted>(?:(?!(?P=quote))(?:[^\\\n\r]|\\[^\n\r])){1,1024})(?P=quote)(?!\w)|(?P<bare>[^\s"'`\\]{1,1024}))"""
UPPER = (r"(?<!MAX_)(?<!MIN_)(?:TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|(?:_|PG|DB)PASS|_PWD|CREDENTIALS?|APIKEY"
         r"|(?<!PRIMARY)(?<!FOREIGN)(?<!PARTITION)(?<!SORT)(?<!CACHE)(?<!PUBLIC)_KEY)"
         r"(?:_(?:PRODUCTION|PROD|DEV|STAGING|STAGE|TEST|QA|LIVE|LOCAL|CI|OLD|NEW|PRIMARY|SECONDARY|BASE|[0-9]{1,3})){0,2}")
ANY_CASE = (r"(?:(?i:(?<!page)(?<!page[_-])(?<!next[_-])(?<!continuation)(?<!max[_-])(?:token|secret|password|passwd|passphrase|credentials?"
            r"|(?:api|access|secret|private|deploy|signing|encryption|account|auth|master)[_-]?key))|_PASS|_PWD|_KEY)")
ENV = re.compile(rf"(?P<head>{UPPER}=){VALUE}")  # NAME=value of an environment file
PAIR = re.compile(rf"""(?P<head>name:[ \t]{{0,3}}["']?[A-Z0-9_]{{0,64}}?{UPPER}["']?[\s\d:|+-]{{0,60}}(?<![a-z])value:[ \t]{{0,3}}){VALUE}""")  # Kubernetes `env`
ASSIGNED = re.compile(rf"""(?P<head>(?P<name>{ANY_CASE})(?P<named>\\?["'])?[ \t]{{0,8}}(?P<op>:=|=>|:|=)[ \t]{{0,8}}){VALUE}""")
LIKELY_NAME, SURE_NAME = re.compile(rf"{ANY_CASE}\Z"), re.compile(rf"{UPPER}\Z")
# Not a literal: $NAME, ${…}, $(…), %NAME%, {{…}}, a path, a URL, a word that says there is none.
REFERENCE = re.compile(r"\$\w+|%\w+%|.*(?:\$\{|\$\(|\{\{|://).*|\.{0,2}(?:/[a-z0-9._-]+)+/?|(?i:true|false|none|null|undefined|<[a-z_ -]+>)", re.S)
DEFAULT = re.compile(r"\$\{\w+:?-[^}$]+\}")  # ${NAME:-literal}
CODE = re.compile(r"[=&*!].*|[A-Za-z_][\w.]*[(\[].*|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", re.S)  # unquoted in a program: a call, an index, an attribute
NAMED_THING = re.compile(r"(?i)(?=.*(?:token|secret|credential|key))(?:[a-z_]\w*|[a-z0-9]+(?:-[a-z0-9]+)+)")  # user1Token, app-credentials-v2
DATE = re.compile(r"\d{4}-\d\d-\d\d\S{0,20}")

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


def literal(value):
    """Whether the value of a name that is surely a secret's is one: not a reference to it."""
    return DEFAULT.fullmatch(value) is not None or not REFERENCE.fullmatch(value)


def likely(name, value, bare=False):
    """Whether the value of a name that code and prose use too looks like a key or a password. bare: without quotes."""
    if len(value) < (8 if bare else 6) or not any(c.isdigit() for c in value) or not literal(value) or DATE.fullmatch(value) or bare and CODE.fullmatch(value):
        return False
    return name.lower().startswith("pass") or not NAMED_THING.fullmatch(value) or not bare and "-" not in value


def hide_literal(m):
    quote = m["quote"] or ""
    return f"{m['head']}{quote}<SECRET>{quote}" if literal(m["quoted"] or m["bare"]) else m.group(0)


def hide_likely(m):
    value, quote = m["quoted"], m["quote"]
    if not value:
        in_url = m["op"] == "=" and m["head"][-1] == "="  # ?token=…&page=2
        value = re.split(r"[,;<>&]" if in_url else r"[,;<>]", m["bare"], maxsplit=1)[0].rstrip("}])")
        quote = m["named"] or ""  # "token": 12345678 becomes a string
    if not likely(m["name"], value, not m["quoted"]):
        return m.group(0)
    return f"{m['head']}{quote}<SECRET>{quote}{'' if m['quoted'] else m['bare'][len(value):]}"


def hide_keys(text):
    """The text without its private keys: whole ones, also with line numbers, diff signs or quotes on each line, and cut-off ones."""
    out, done, begin, end = [], 0, KEY_BEGIN.search(text), None
    while begin:
        after = KEY_BEGIN.search(text, begin.end())
        if end is None or end[0] < begin.end():
            found = KEY_END.search(text, begin.end())
            end = found.span() if found else (len(text) + KEY_MAX, 0)
        limit = min(end[0], after.start() if after else len(text), begin.end() + KEY_MAX)
        first = KEY_BODY.search(text, begin.end(), min(limit, begin.end() + 600))
        if first:
            stop = end[1] if end[0] == limit else max(m.end() for m in KEY_BODY.finditer(text, first.start(), limit))
            out += [text[done:begin.start()], "<SECRET>"]
            done = stop
        begin = after
    return "".join(out) + text[done:]


def hide_in_text(text):
    text = BEARER.sub(r"\1<SECRET>", URL_PASSWORD.sub(r"\1<SECRET>", SHAPES.sub("<SECRET>", hide_keys(text))))
    return ASSIGNED.sub(hide_likely, PAIR.sub(hide_literal, ENV.sub(hide_literal, text)))


def hide_in(value):
    """A JSON value with the secrets of its strings, and those its names tell, hidden."""
    if isinstance(value, str):
        return hide_secrets(value)
    if isinstance(value, list):
        return [hide_in(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for name, v in value.items():
        out[name] = hide_in(v)
        if isinstance(v, (str, int)) and (LIKELY_NAME.search(name) and likely(LIKELY_NAME.search(name).group(), str(v))
                                          or name == "value" and v != "" and SURE_NAME.search(str(value.get("name"))) and literal(str(v))):
            out[name] = "<SECRET>"
    return out


def exact(number):
    """A JSON float as Python's, if that is the same number."""
    value = float(number)
    if decimal.Decimal(repr(value)) != decimal.Decimal(number):
        raise ValueError("a number Python can't hold")
    return value


def once(pairs):
    """A JSON object, if no name repeats."""
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a repeated name")
    return out


def hide_secrets(text):
    """The text with its secrets hidden. JSON, also JSON in a string of it, stays valid, and unchanged when it holds none.
    What Python couldn't write back the same, or would take much memory to read, is handled as plain text."""
    if text.lstrip()[:1] in ("{", "[") and text.count("{") + text.count("[") <= MAX_NODES:
        try:
            with PARSING:
                doc = json.loads(text, parse_float=exact, object_pairs_hook=once)
                clean = hide_in(doc)
                if clean == doc:
                    return text
                out = json.dumps(clean, ensure_ascii=False, indent=2 if text.lstrip()[1:2] in ("\n", "\r") else None)
                return json.dumps(clean) if HALF_CHARACTER.search(out) else out
        except (ValueError, ArithmeticError, RecursionError):
            pass
    return hide_in_text(text)


def mask(text):
    return EMAIL.sub(lambda m: m.group(0) if m.group(2).lower() in ALLOWED else m.group(1) + "<EMAIL>", text)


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
            else:
                text = hide_secrets(text)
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
