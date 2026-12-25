#!/usr/bin/env python3
"""lab: the laptop harness for the AI Platform Lab (ADR 0017). Python 3.10+, standard library only.

  lab setup                 pinned OpenCode check, config from the repo template, web search on,
                            catalog agents and skills linked into OpenCode's config directory
  lab tunnel up|down|status SSH tunnel to the gateway (8080) and Keycloak (8081); optional
  lab login [--user U]      sign in to realm contoso (lab-cli, PKCE); refresh token in ~/.config/lab
  lab proxy [--port P]      127.0.0.1:8089 -> gateway (api.lab), with a valid access token on every request
  lab approvals [approve|reject ID]
                            workflow runs waiting for you, or your decision on one; needs no lab proxy
  lab doctor                one PASS/WARN/FAIL line per link in the path, exit 1 on any FAIL

Convenience, not control (ADR 0003): every rule is enforced server-side.
Local settings (never in Git) live in ~/.config/lab/config as key=value lines:
  ssh_target=<you>@<vm>     required for `lab tunnel`
  gateway_url, code_url, auth_host, issuer, login_user, proxy_port   optional overrides
                            (gateway_url=http://localhost:8080: over the tunnel, not api.lab)
"""
import argparse
import base64
import datetime
import hashlib
import http.client
import http.server
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
TEMPLATE = REPO / "clients/opencode/opencode.json.example"
VERSION_FILE = REPO / "clients/opencode/VERSION"
AGENTS = REPO / "clients/opencode/agents"  # generated from the catalog
SKILLS = REPO / "tenants/contoso/agents/skills"
# Folders our links point to in any checkout, the older layout too: only those links are ours to relink or remove.
OURS = (("clients", "opencode", "agents"), ("contoso", "agents"), ("contoso", "agents", "skills"), ("catalog", "agents"), ("catalog", "skills"))
MODELS = ("coder", "fast", "judge")
FORWARDS = ("8080:127.0.0.1:30080", "8081:127.0.0.1:30081")  # gateway NodePort, Keycloak NodePort
DEFAULTS = {
    "gateway_url": "https://api.lab.xmunoz.dev",  # the public model API; the tunnel's is localhost:8080
    "code_url": "https://code.lab.xmunoz.dev/",
    "auth_host": "auth.lab.xmunoz.dev",
    "issuer": "",  # empty: https://<auth_host>/realms/contoso
    "login_user": "marta",
    "proxy_port": "8089",  # the port in clients/opencode/opencode.json.example
}
CLIENT_ID = "lab-cli"
REFRESH_MARGIN = 30  # seconds: refresh an access token this long before it expires
ENV_CONTENT = "# Written by `lab setup` (clients/lab). Sourced from ~/.bashrc.\nexport OPENCODE_ENABLE_EXA=1\n"
BASHRC_LINE = '[ -f "$HOME/.config/lab/env" ] && . "$HOME/.config/lab/env"  # lab harness'


def home() -> Path:
    return Path.home()


def oc_config() -> Path:
    return home() / ".config/opencode/opencode.json"


def oc_dir() -> Path:
    return home() / ".config/opencode"


def lab_dir() -> Path:
    return home() / ".config/lab"


def pinned() -> str:
    return VERSION_FILE.read_text().strip()


def install_cmd() -> str:
    return f"npm i -g opencode-ai@{pinned()}"


def opencode_version() -> str | None:
    """Installed OpenCode version, or None if it isn't on PATH or doesn't answer."""
    try:
        out = subprocess.run(["opencode", "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"\d+\.\d+\.\d+", out)
    return m.group(0) if m else None


def read_config() -> dict:
    cfg = dict(DEFAULTS)
    p = lab_dir() / "config"
    if p.is_file():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg


def via_tunnel(cfg: dict) -> bool:
    """True when gateway_url is the tunnel's local end, not api.lab."""
    return urllib.parse.urlsplit(cfg["gateway_url"]).hostname in ("localhost", "127.0.0.1")


def ssh_target(cfg: dict) -> str | None:
    t = cfg.get("ssh_target", "")
    return t if t and not t.startswith("-") else None


def same_json(path: Path, ref: Path) -> bool:
    try:
        return json.loads(path.read_text()) == json.loads(ref.read_text())
    except (OSError, ValueError):
        return False


def has_line(path: Path, line: str) -> bool:
    return path.is_file() and line in path.read_text().splitlines()


# --- setup ---------------------------------------------------------------------------------------

def write_opencode_config() -> str:
    dst = oc_config()
    if same_json(dst, TEMPLATE):
        return "unchanged"
    dst.parent.mkdir(parents=True, exist_ok=True)
    note = "written"
    if dst.exists():
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bak = dst.with_name(f"{dst.name}.bak.{stamp}")
        n = 1
        while bak.exists():
            bak = dst.with_name(f"{dst.name}.bak.{stamp}.{n}")
            n += 1
        dst.rename(bak)
        note = f"written (previous file kept as {bak.name})"
    dst.write_bytes(TEMPLATE.read_bytes())
    return note


def write_env() -> str:
    p = lab_dir() / "env"
    if p.is_file() and p.read_text() == ENV_CONTENT:
        return "unchanged"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(ENV_CONTENT)
    return "written"


def add_bashrc_line() -> str:
    p = home() / ".bashrc"
    if has_line(p, BASHRC_LINE):
        return "unchanged"
    text = p.read_text() if p.is_file() else ""
    sep = "" if not text or text.endswith("\n") else "\n"
    p.write_text(f"{text}{sep}{BASHRC_LINE}\n")
    return "source line added"


def catalog_links() -> list[tuple[Path, Path]]:
    """(source in the repo, link in OpenCode's global config) for each catalog agent and skill."""
    agents = sorted(AGENTS.glob("*.md"))
    skills = sorted(d.parent for d in SKILLS.glob("*/SKILL.md"))
    return ([(a, oc_dir() / "agents" / a.name) for a in agents]
            + [(d, oc_dir() / "skills" / d.name) for d in skills])


def ours(target: Path) -> bool:
    return any(target.parent.parts[-len(tail):] == tail for tail in OURS)


def link_catalog() -> list[tuple[str, str]]:
    """Symlink catalog agents and skills; never touch a real file or directory of the same name."""
    results = []
    # Our links to an agent or skill that left the catalog (e.g. a rename) would dangle.
    for d in (oc_dir() / "agents", oc_dir() / "skills"):
        for link in sorted(d.glob("*")) if d.is_dir() else []:
            target = Path(os.readlink(link)) if link.is_symlink() else None
            if target and not link.exists() and ours(target):
                link.unlink()
                results.append((f"~/{link.relative_to(home())}", "removed (no longer in the catalog)"))
    for src, dst in catalog_links():
        name = f"~/{dst.relative_to(home())}"
        if dst.is_symlink():
            target = Path(os.readlink(dst))
            if target == src:
                results.append((name, "unchanged"))
                continue
            if not ours(target) or target.name != src.name:
                results.append((name, f"WARN: symlink to {target}, left alone"))
                continue
            dst.unlink()  # our link from an old checkout path
            note = "relinked"
        elif dst.exists():
            results.append((name, "WARN: exists and is not a symlink, left alone"))
            continue
        else:
            note = "linked"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(src)
        results.append((name, note))
    return results


def cmd_setup(_args) -> int:
    have, want = opencode_version(), pinned()
    if have != want:
        print(f"opencode: found {have or 'none'}, pinned {want} (clients/opencode/VERSION). Install it:")
        print(f"  {install_cmd()}")
        return 1
    print(f"opencode: {have} (pinned)")
    results = [
        ("~/.config/opencode/opencode.json", write_opencode_config()),
        ("~/.config/lab/env", write_env()),
        ("~/.bashrc", add_bashrc_line()),
        *link_catalog(),
    ]
    for name, res in results:
        print(f"{name}: {res}")
    if all(res == "unchanged" or res.startswith("WARN") for _, res in results):
        print("lab setup: unchanged")
    else:
        print("lab setup: done. Open a new shell (web search needs OPENCODE_ENABLE_EXA), then `lab doctor`.")
    return 0


# --- tunnel --------------------------------------------------------------------------------------

def socket_path() -> Path:
    return lab_dir() / "tunnel.sock"


def tunnel_is_up(target: str) -> bool:
    r = subprocess.run(["ssh", "-S", str(socket_path()), "-O", "check", target], capture_output=True)
    return r.returncode == 0


def cmd_tunnel(args) -> int:
    target = ssh_target(read_config())
    if not target:
        print(f"no ssh_target in {lab_dir() / 'config'}. Add a line like:\n  ssh_target=<you>@<vm>",
              file=sys.stderr)
        return 2
    if len(str(socket_path()).encode()) > 90:  # sun_path is 108 bytes; ssh -M adds a temporary suffix
        print(f"control socket path too long for ssh: {socket_path()}", file=sys.stderr)
        return 2
    up = tunnel_is_up(target)
    if args.action == "status":
        print(f"tunnel: {'up' if up else 'down'} ({target})")
        return 0 if up else 1
    if args.action == "down":
        if not up:
            print("tunnel: already down")
            return 0
        subprocess.run(["ssh", "-S", str(socket_path()), "-O", "exit", target], capture_output=True)
        if tunnel_is_up(target):
            print(f"tunnel: still up; close it with  ssh -S {socket_path()} -O exit {target}", file=sys.stderr)
            return 1
        print("tunnel: down")
        return 0
    if up:
        print(f"tunnel: already up ({target})")
        return 0
    lab_dir().mkdir(parents=True, exist_ok=True)
    cmd = ["ssh", "-f", "-N", "-M", "-S", str(socket_path()),
           "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30"]
    for fwd in FORWARDS:
        cmd += ["-L", fwd]
    cmd.append(target)
    rc = subprocess.run(cmd).returncode  # not captured: ssh may prompt for a passphrase
    if rc != 0 or not tunnel_is_up(target):
        print(f"tunnel: failed to start (ssh exit {rc}). Is a port in use?  ss -ltnp | grep -E ':808[01] '",
              file=sys.stderr)
        return 1
    print(f"tunnel: up ({target}): localhost:8080 -> gateway, localhost:8081 -> Keycloak")
    return 0


# --- login and token store -----------------------------------------------------------------------

class LoginRequired(Exception):
    """No usable refresh token: the user has to run `lab login`."""


def issuer(cfg: dict) -> str:
    return (cfg.get("issuer") or f"https://{cfg['auth_host']}/realms/contoso").rstrip("/")


def token_file() -> Path:
    return lab_dir() / "token.json"


def load_tokens() -> dict | None:
    try:
        t = json.loads(token_file().read_text())
    except (OSError, ValueError):
        return None
    return t if isinstance(t, dict) and t.get("refresh_token") else None


def save_tokens(data: dict) -> None:
    """Atomic write, mode 0600 from the start: the refresh token is a credential."""
    d = lab_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    tmp = d / f"token.json.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, token_file())
    finally:
        tmp.unlink(missing_ok=True)


def token_request(iss: str, form: dict) -> dict:
    """POST to the realm's token endpoint. Raises OSError (incl. HTTPError) or ValueError."""
    req = urllib.request.Request(f"{iss}/protocol/openid-connect/token", method="POST",
                                 data=urllib.parse.urlencode(form).encode(),
                                 headers={"content-type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=15) as r:
        t = json.load(r)
    if not isinstance(t, dict) or not t.get("access_token"):
        raise ValueError("no access_token in the answer")
    return t


def jwt_claims(token: str) -> dict:
    """The payload of a JWT, for display only (not verified: the gateway verifies)."""
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


def clock(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")


def stored_with(stored: dict, t: dict) -> dict:
    """The token file after a token answer: Keycloak rotates the refresh token on every refresh."""
    return {**stored, "refresh_token": t.get("refresh_token") or stored["refresh_token"],
            "refresh_expires_at": int(time.time() + int(t.get("refresh_expires_in") or 0))}


def cmd_login(args) -> int:
    cfg = read_config()
    iss, user = issuer(cfg), args.user or cfg["login_user"]
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    result: dict = {}

    class Callback(http.server.BaseHTTPRequestHandler):
        timeout = 5  # an idle browser preconnect must not block the real redirect

        def do_GET(self):  # noqa: N802 (stdlib name)
            u = urllib.parse.urlsplit(self.path)
            if u.path != "/cb":
                self.send_error(404)
                return
            q = urllib.parse.parse_qs(u.query)
            if q.get("state", [""])[0] != state:
                result["error"] = "state mismatch"
            elif "error" in q:
                result["error"] = q["error"][0]
            elif "code" in q:
                result["code"] = q["code"][0]
            else:
                result["error"] = "no code in the redirect"
            body = b"lab login: done, you can close this tab.\n" if "code" in result else \
                b"lab login failed: see the terminal.\n"
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Callback)
    srv.timeout = 1
    redirect = f"http://127.0.0.1:{srv.server_address[1]}/cb"
    params = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": redirect, "scope": "openid",
              "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "login_hint": user}
    if args.user:  # don't let the browser's SSO cookie silently reuse another user
        params["prompt"] = "login"
    url = f"{iss}/protocol/openid-connect/auth?{urllib.parse.urlencode(params)}"
    print(f"lab login: sign in as {user} in the browser. If it doesn't open, visit:\n  {url}")
    try:
        webbrowser.open(url)
    except webbrowser.Error:
        pass
    deadline = time.monotonic() + 300
    try:
        while not result and time.monotonic() < deadline:
            srv.handle_request()
    finally:
        srv.server_close()
    if "code" not in result:
        print(f"lab login: failed ({result.get('error', 'no answer within 5 min')})", file=sys.stderr)
        return 1
    try:
        t = token_request(iss, {"grant_type": "authorization_code", "code": result["code"],
                                "redirect_uri": redirect, "client_id": CLIENT_ID, "code_verifier": verifier})
    except (OSError, ValueError) as e:
        print(f"lab login: token request failed: {e}", file=sys.stderr)
        return 1
    if not t.get("refresh_token"):
        print("lab login: no refresh token in the answer", file=sys.stderr)
        return 1
    name = jwt_claims(t.get("id_token") or t["access_token"]).get("preferred_username", "?")
    stored = stored_with({"issuer": iss, "client_id": CLIENT_ID, "user": name}, t)
    save_tokens(stored)
    print(f"lab login: signed in as {name}; session until {clock(stored['refresh_expires_at'])} "
          f"if used at least every {int(t.get('refresh_expires_in') or 0) // 60} min. Next: lab proxy")
    return 0


# --- proxy ---------------------------------------------------------------------------------------

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
              "te", "trailer", "transfer-encoding", "upgrade"}


class Tokens:
    """The access token in memory; refreshed on demand (never in the background, so the realm's
    SSO idle limit still applies) and serialised so parallel requests don't lose a rotation."""

    def __init__(self):
        self.lock = threading.Lock()
        self.access, self.expires, self.refresh = None, 0.0, None

    def get(self) -> str:
        with self.lock:
            stored = load_tokens()
            if not stored or not stored.get("issuer"):
                self.access = None
                raise LoginRequired
            if stored["refresh_token"] != self.refresh:  # a new `lab login` (maybe another user)
                self.access = None
            if self.access and self.expires - time.time() > REFRESH_MARGIN:
                return self.access
            try:
                t = token_request(stored["issuer"], {"grant_type": "refresh_token", "client_id": CLIENT_ID,
                                                     "refresh_token": stored["refresh_token"]})
            except (OSError, ValueError) as e:
                self.access = None
                raise LoginRequired from e
            self.access, self.expires = t["access_token"], time.time() + int(t.get("expires_in") or 60)
            new = stored_with(stored, t)
            save_tokens(new)
            self.refresh = new["refresh_token"]
            return self.access


def make_proxy(cfg: dict, port: int, tokens=None):
    """A handler class forwarding to gateway_url; `tokens.get()` gives the access token
    (default: the `lab login` session; evals pass client credentials)."""
    up = urllib.parse.urlsplit(cfg["gateway_url"])
    conn_cls = http.client.HTTPSConnection if up.scheme == "https" else http.client.HTTPConnection
    base = up.path.rstrip("/")
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    tokens = tokens or Tokens()

    class Proxy(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def answer(self, code: int, msg: str):
            body = json.dumps({"error": {"message": msg, "type": "lab_proxy"}}).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def forward(self):
            # Browsers send Origin or Sec-Fetch-*; a rebound DNS name sends a foreign Host.
            # None of them may borrow the token.
            if (any(k.lower() == "origin" or k.lower().startswith("sec-fetch-") for k in self.headers)
                    or self.headers.get("host") not in hosts):
                self.close_connection = True
                return self.answer(403, "lab proxy: browser or foreign Host refused")
            if "chunked" in self.headers.get("transfer-encoding", "").lower():
                self.close_connection = True
                return self.answer(411, "lab proxy: send a content-length")
            try:
                n = int(self.headers.get("content-length") or 0)
                if n < 0:
                    raise ValueError
            except ValueError:
                self.close_connection = True
                return self.answer(400, "lab proxy: bad content-length")
            body = self.rfile.read(n) if n else None
            try:
                token = tokens.get()
            except LoginRequired:
                return self.answer(401, "lab proxy: no valid session, run lab login")
            named = {h.strip().lower() for h in self.headers.get("connection", "").split(",")}
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in HOP_BY_HOP | named | {"host", "authorization", "content-length"}}
            headers["Authorization"] = f"Bearer {token}"
            if body is not None:
                headers["Content-Length"] = str(len(body))
            conn = conn_cls(up.hostname, up.port, timeout=30)
            try:
                conn.request(self.command, base + self.path, body=body, headers=headers)
                conn.sock.settimeout(None)  # MCP and SSE streams stay open as long as they like;
                # a dead tunnel ends them when ssh's ServerAliveInterval closes the forward
                resp = conn.getresponse()
            except OSError as e:
                conn.close()
                hint = " (lab tunnel up?)" if via_tunnel(cfg) else ""
                return self.answer(502, f"lab proxy: gateway {cfg['gateway_url']}: {e}{hint}")
            try:
                self.send_response(resp.status, resp.reason)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP_BY_HOP | {"server", "date"}:  # send_response adds its own
                        self.send_header(k, v)
                chunked = (resp.getheader("content-length") is None and self.command != "HEAD"
                           and resp.status not in (204, 304))
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while data := resp.read1(65536):  # as it arrives: SSE must not wait for a full buffer
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if chunked else data)
                    self.wfile.flush()
                if chunked:
                    self.wfile.write(b"0\r\n\r\n")
            except OSError:  # client went away, or the gateway cut the stream
                self.close_connection = True
            finally:
                conn.close()

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = forward

    return Proxy


def cmd_proxy(args) -> int:
    cfg = read_config()
    port = args.port or int(cfg["proxy_port"])
    try:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_proxy(cfg, port))
    except OSError as e:
        print(f"lab proxy: can't listen on 127.0.0.1:{port}: {e}", file=sys.stderr)
        return 1
    stored = load_tokens()
    who = f"as {stored.get('user', '?')}" if stored else "with no session yet (run lab login)"
    print(f"lab proxy: 127.0.0.1:{port} -> {cfg['gateway_url']} {who}. Ctrl-C stops it.", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


# --- approvals -----------------------------------------------------------------------------------

def read_mcp(r) -> dict:
    """The JSON-RPC message of an MCP answer: plain JSON, or the first `data:` line of an SSE stream."""
    if r.headers.get_content_type() != "text/event-stream":
        return json.load(r)
    for raw in r:
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith("data:"):
            return json.loads(line[5:])
    raise ValueError("an empty event stream")


def initialize(client: str) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": client, "version": "1"}}}


def call_tool(cfg: dict, token: str, name: str, args: dict) -> tuple[str, bool]:
    """(text, is it an error) of one tool call on the gateway's /mcp. Raises OSError or ValueError."""
    url = cfg["gateway_url"].rstrip("/") + "/mcp"
    # A redirect must not carry the token elsewhere; the tunnel's end is never behind a proxy.
    opener = urllib.request.build_opener(NoRedirect, *([urllib.request.ProxyHandler({})] if via_tunnel(cfg) else []))
    headers = {"authorization": f"Bearer {token}", "content-type": "application/json",
               "accept": "application/json, text/event-stream"}

    def post(msg, timeout):
        return opener.open(urllib.request.Request(url, data=json.dumps(msg).encode(), method="POST", headers=headers), timeout=timeout)
    with post(initialize("lab-approvals"), 30) as r:
        sid = r.headers.get("mcp-session-id")
    if sid:
        headers["mcp-session-id"] = sid
    post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 30).close()
    # Long: an approval answers when the steps after it have run.
    with post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": args}}, 300) as r:
        msg = read_mcp(r)
    if not isinstance(msg, dict) or not isinstance(msg.get("result"), dict):
        err = msg.get("error") if isinstance(msg, dict) else None
        return str((err or {}).get("message") or "no result in the answer"), True
    text = "\n".join(p.get("text", "") for p in msg["result"].get("content") or [] if p.get("type") == "text")
    return text, bool(msg["result"].get("isError"))


def shown(text) -> str:
    """Text others wrote, safe for a terminal: an escape sequence could rewrite what is being approved."""
    return "".join(c if c.isprintable() or c == "\n" else "\ufffd" for c in str(text))


def cmd_approvals(args) -> int:
    if bool(args.action) != bool(args.id):
        print("lab approvals: give the run's id, e.g.  lab approvals approve 1a2b3c4d", file=sys.stderr)
        return 2
    cfg = read_config()
    try:
        token = Tokens().get()
    except LoginRequired:
        print("lab approvals: no valid session, run lab login", file=sys.stderr)
        return 1
    try:
        text, failed = call_tool(cfg, token, args.action or "list_pending_approvals", {"id": args.id} if args.id else {})
        rows = [] if failed or args.action else json.loads(text)
    except (OSError, ValueError, http.client.HTTPException) as e:
        again = "; the run may have gone on: list the approvals before you try again" if args.action else ""
        print(f"lab approvals: {cfg['gateway_url']}/mcp: {e}{again}", file=sys.stderr)
        return 1
    if failed:
        print(f"lab approvals: {shown(text)}", file=sys.stderr)
        return 1
    if args.action:
        print(shown(text))
        return 0
    user = jwt_claims(token).get("preferred_username", "you")
    if not rows:
        print(f"No workflow run waits for {user}.")
    for r in rows:
        since = datetime.datetime.fromtimestamp(r["since"]).strftime("%Y-%m-%d %H:%M")
        print(shown(f"{r['id']}  {r['workflow']}  asked by {r['requester']}  {since}").replace("\n", " "))
        print("    " + shown(r["text"]).replace("\n", "\n    "))
    if rows:
        print(f"Decide as {user}:  lab approvals approve <id>  |  lab approvals reject <id>")
    return 0


# --- doctor --------------------------------------------------------------------------------------

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check_version():
    have, want = opencode_version(), pinned()
    if have == want:
        return "PASS", f"opencode {have} (pinned)", None
    return "FAIL", f"opencode {have or 'not found'}, pinned {want}", install_cmd()


def check_config():
    if same_json(oc_config(), TEMPLATE):
        return "PASS", "config ~/.config/opencode/opencode.json matches the template", None
    return "FAIL", "config ~/.config/opencode/opencode.json differs from the template", "lab setup"


def check_exa():
    if not ((lab_dir() / "env").is_file() and "OPENCODE_ENABLE_EXA=1" in (lab_dir() / "env").read_text()
            and has_line(home() / ".bashrc", BASHRC_LINE)):
        return "FAIL", "OPENCODE_ENABLE_EXA not set up in ~/.config/lab/env + ~/.bashrc", "lab setup"
    if os.environ.get("OPENCODE_ENABLE_EXA") != "1":
        return "WARN", "OPENCODE_ENABLE_EXA set up, but not in this shell (open a new one)", None
    return "PASS", "OPENCODE_ENABLE_EXA=1 (web search)", None


def check_tunnel(cfg):
    if not via_tunnel(cfg):
        return "PASS", f"tunnel not needed (gateway {cfg['gateway_url']})", None
    target = ssh_target(cfg)
    if not target:
        return "FAIL", "tunnel: no ssh_target", f"add ssh_target=<you>@<vm> to {lab_dir() / 'config'}"
    if tunnel_is_up(target):
        return "PASS", f"tunnel up ({target})", None
    return "FAIL", f"tunnel down ({target})", "lab tunnel up"


def check_login(cfg):
    t = load_tokens()
    if not t:
        return "FAIL", "login: not signed in", "lab login"
    user, exp = t.get("user", "?"), t.get("refresh_expires_at", 0)
    if exp <= time.time():
        return "FAIL", f"login: session of {user} expired at {clock(exp)}", "lab login"
    if token_file().stat().st_mode & 0o077:
        return "WARN", f"login: {token_file()} is readable by others (chmod 600 it)", None
    port = int(cfg["proxy_port"])
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        return "WARN", (f"login: {user}, session until {clock(exp)}; "
                        f"lab proxy not running on :{port} (start it: lab proxy)"), None
    return "PASS", f"login: {user}, session until {clock(exp)} (extends with use); lab proxy on :{port}", None


def via_proxy(cfg) -> str:
    """The gateway as OpenCode reaches it: through `lab proxy`, which adds the user's token (the
    gateway answers 401 without one)."""
    return f"http://127.0.0.1:{int(cfg['proxy_port'])}"


def proxy_fix(e: Exception, cfg: dict) -> str:
    if isinstance(e, urllib.error.HTTPError) and e.code == 401:
        return "lab login"
    if isinstance(e, urllib.error.URLError) and isinstance(e.reason, ConnectionRefusedError):
        return "lab proxy (in another terminal, or lab proxy &)"
    gw = "check the gateway (kubectl -n platform get pods over the tunnel)"
    if not via_tunnel(cfg):
        return f"lab proxy; if it runs, check {cfg['gateway_url']} answers, then {gw}"
    if isinstance(e, urllib.error.HTTPError) and e.code == 502:
        return f"lab tunnel up; if it is up, {gw}"
    return f"lab tunnel up; lab proxy; if both run, {gw}"


def check_models(cfg):
    url = via_proxy(cfg) + "/v1/models"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send localhost to a proxy
    try:
        with opener.open(url, timeout=5) as r:
            ids = {m.get("id") for m in json.load(r).get("data", [])}
    except (OSError, ValueError, AttributeError) as e:
        return "FAIL", f"GET {url}: {e}", proxy_fix(e, cfg)
    missing = [m for m in MODELS if m not in ids]
    if missing:
        return "FAIL", f"GET {url}: missing {', '.join(missing)}", \
            "check the gateway's model aliases (kubectl -n platform get pods over the tunnel)"
    return "PASS", f"GET {url} lists {', '.join(MODELS)} (via lab proxy)", None


def check_mcp(cfg):
    """An MCP `initialize` on /mcp answers, through `lab proxy`. WARN-only: the tools are optional."""
    url = via_proxy(cfg) + "/mcp"
    body = json.dumps(initialize("lab-doctor")).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "content-type": "application/json", "accept": "application/json, text/event-stream"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send localhost to a proxy
    try:
        with opener.open(req, timeout=10) as r:
            msg = read_mcp(r)
    except (OSError, ValueError) as e:
        return "WARN", f"MCP initialize on {url}: {e} (fix: {proxy_fix(e, cfg)})", None
    result = msg.get("result") if isinstance(msg, dict) else None
    if not isinstance(result, dict) or not result.get("protocolVersion"):
        return "WARN", f"MCP initialize on {url}: no result in the answer", None
    server = (result.get("serverInfo") or {}).get("name", "?")
    return "PASS", f"MCP initialize on {url}: {server}, protocol {result['protocolVersion']}", None


def check_public(cfg):
    """code.lab answers with a valid certificate and its sign-in redirects to realm contoso on the
    auth host. WARN-only."""
    start = urllib.parse.urljoin(cfg["code_url"], "oauth/oidc/login")
    url, auth = start, cfg["auth_host"]
    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    host = urllib.parse.urlsplit(url).hostname
    for _ in range(5):
        try:
            with opener.open(url, timeout=10) as r:
                return "WARN", f"{url} answered {r.status}, no redirect to {auth} (not deployed yet?)", None
        except urllib.error.HTTPError as e:
            loc = e.headers.get("location")
            if e.code not in (301, 302, 303, 307, 308) or not loc:
                return "WARN", f"{url} answered {e.code}, no redirect to {auth} (not deployed yet?)", None
            url = urllib.parse.urljoin(url, loc)
            nxt = urllib.parse.urlsplit(url).hostname
            if nxt == auth:
                if not urllib.parse.urlsplit(url).path.startswith("/realms/contoso/"):
                    return "WARN", f"{start} redirects to {url.split('?')[0]}, not realm contoso", None
                tls = "valid certificate" if start.startswith("https://") else "plain http, no certificate"
                return "PASS", f"{start} redirects to realm contoso on {auth} ({tls})", None
            if nxt != host:
                return "WARN", f"{start} redirects to {nxt}, not {auth}", None
        except (OSError, ssl.SSLError) as e:  # URLError, certificate errors, refused, timeouts
            reason = getattr(e, "reason", e)
            return "WARN", f"{start}: {reason} (not deployed yet?)", None
    return "WARN", f"{start}: too many redirects", None


def cmd_doctor(_args) -> int:
    cfg = read_config()
    checks = [check_version, check_config, check_exa, lambda: check_tunnel(cfg), lambda: check_login(cfg),
              lambda: check_models(cfg), lambda: check_mcp(cfg), lambda: check_public(cfg)]
    failed = 0
    for check in checks:
        status, msg, fix = check()
        print(f"{status} {msg}")
        if status == "FAIL":
            failed += 1
            print(f"     fix: {fix}")
    print(f"lab doctor: {failed} FAIL" if failed else "lab doctor: ok")
    return 1 if failed else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="lab", description="AI Platform Lab laptop harness (ADR 0017).")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="{setup,tunnel,login,proxy,approvals,doctor}")
    sub.add_parser("setup", help="check the pinned OpenCode, write its config, turn on web search, link the catalog").set_defaults(fn=cmd_setup)
    t = sub.add_parser("tunnel", help="SSH tunnel to the VM: up, down or status (exit 0 up, 1 down)")
    t.add_argument("action", choices=["up", "down", "status"])
    t.set_defaults(fn=cmd_tunnel)
    lg = sub.add_parser("login", help="sign in to realm contoso in the browser (client lab-cli, PKCE)")
    lg.add_argument("--user", help="login hint; forces a fresh login (default: login_user, marta)")
    lg.set_defaults(fn=cmd_login)
    px = sub.add_parser("proxy", help="local proxy to the gateway that adds a valid access token")
    px.add_argument("--port", type=int, help="default: proxy_port, 8089")
    px.set_defaults(fn=cmd_proxy)
    ap = sub.add_parser("approvals", help="workflow runs waiting for your approval; approve or reject one by its id")
    ap.add_argument("action", nargs="?", choices=["approve", "reject"], help="default: list them")
    ap.add_argument("id", nargs="?", help="the run's id, from the list")
    ap.set_defaults(fn=cmd_approvals)
    sub.add_parser("doctor", help="check every link from laptop to gateway, exit 1 on any FAIL").set_defaults(fn=cmd_doctor)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
