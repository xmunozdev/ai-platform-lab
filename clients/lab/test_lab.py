"""Tests for clients/lab/lab.py. Stdlib only; no network, no cluster.

Each test runs lab.py as a subprocess with a fake HOME, stub `opencode` and `ssh` on PATH and,
where needed, a local stub HTTP server standing in for the gateway and the public endpoint.
Run: python3 -m unittest discover -s clients/lab -p 'test_*.py'
"""
import ast
import http.client
import http.server
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE / "lab.py"
REPO = HERE.parent.parent
TEMPLATE = REPO / "clients/opencode/opencode.json.example"
AGENTS = sorted((REPO / "clients/opencode/agents").glob("*.md"))
SKILLS = sorted(d.parent for d in (REPO / "tenants/contoso/agents/skills").glob("*/SKILL.md"))
INIT_RESULT = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
               "serverInfo": {"name": "stub-mcp", "version": "0"}}
PINNED = (REPO / "clients/opencode/VERSION").read_text().strip()

OPENCODE_STUB = '#!/bin/sh\necho "${STUB_OC_VERSION}"\n'
# Logs every call; -M opens the "tunnel", -O check/exit query or close it.
SSH_STUB = """#!/bin/sh
echo "$*" >>"$HOME/ssh.calls"
op=""; prev=""
for a in "$@"; do [ "$prev" = "-O" ] && op="$a"; prev="$a"; done
case "$op" in
  check) [ -f "$HOME/tunnel.up" ] && exit 0; echo "Control socket connect: No such file" >&2; exit 255 ;;
  exit) rm -f "$HOME/tunnel.up"; exit 0 ;;
esac
case " $* " in *" -M "*) touch "$HOME/tunnel.up" ;; esac
exit 0
"""


class Stub(http.server.BaseHTTPRequestHandler):
    models = ["coder", "contoso-assistant", "fast", "judge"]
    mcp = "json"  # how POST /mcp answers an initialize: json, sse or 404
    status = 200  # what every call answers instead, e.g. 401 like lab proxy without a session
    realm = "contoso"  # where Open WebUI's sign-in redirects

    def refuse(self):
        if self.status == 200:
            return False
        self.send_response(self.status)
        self.send_header("content-length", "0")
        self.end_headers()
        return True

    def do_POST(self):  # noqa: N802 (stdlib name)
        if self.refuse():
            return
        req = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if self.path != "/mcp" or self.mcp == "404" or req.get("method") != "initialize":
            self.send_response(404)
            self.end_headers()
            return
        msg = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": INIT_RESULT})
        sse = self.mcp == "sse"
        body = (f"event: message\ndata: {msg}\n\n" if sse else msg).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream" if sse else "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 (stdlib name)
        if self.path != "/" and self.refuse():
            return
        if self.path == "/v1/models":
            body = json.dumps({"object": "list", "data": [{"id": m, "object": "model"} for m in self.models]})
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(body.encode())
        elif self.path == "/oauth/oidc/login":  # like Open WebUI: first a same-host hop, then the IdP
            self.send_response(302)
            self.send_header("location", "/oauth/oidc/start")
            self.end_headers()
        elif self.path == "/oauth/oidc/start":
            self.send_response(302)
            self.send_header("location", f"https://auth.test/realms/{self.realm}/protocol/openid-connect/auth?x=1")
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


TOKEN_PATH = "/realms/contoso/protocol/openid-connect/token"
SSE_PARTS = [b"data: {\"n\": 1}\n\n", b"data: {\"n\": 2}\n\n", b"data: [DONE]\n\n"]


class GatewayStub(http.server.BaseHTTPRequestHandler):
    """Keycloak's token endpoint plus a gateway that streams SSE in chunks; records what it got."""
    protocol_version = "HTTP/1.1"
    token_ok = True

    def send(self, code, body):
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802 (stdlib name)
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if self.path == TOKEN_PATH:
            self.server.token_calls.append(urllib.parse.parse_qs(body.decode()))
            if not self.token_ok:
                return self.send(400, b'{"error": "invalid_grant"}')
            return self.send(200, json.dumps({"access_token": "a2", "expires_in": 300, "refresh_token": "r2",
                                              "refresh_expires_in": 1800}).encode())
        self.server.upstream.append((self.path, self.headers.get_all("authorization"), body))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        for part in SSE_PARTS:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")

    def log_message(self, *args):
        pass


class LabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.home.mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        for name, body in (("opencode", OPENCODE_STUB), ("ssh", SSH_STUB)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "STUB_OC_VERSION": PINNED}

    def tearDown(self):
        self.tmp.cleanup()

    def lab(self, *args, **env):
        return subprocess.run([sys.executable, str(LAB), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=30)

    def config(self, **kv):
        p = self.home / ".config/lab/config"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# lab harness config\n" + "".join(f"{k}={v}\n" for k, v in kv.items()))

    def serve(self, models=("coder", "fast", "judge"), mcp="json", status=200, realm="contoso"):
        handler = type("H", (Stub,), {"models": list(models), "mcp": mcp, "status": status, "realm": realm})
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def closed_port(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), Stub)
        port = srv.server_address[1]
        srv.server_close()
        return f"http://127.0.0.1:{port}/"


class TestAC1Cli(LabTest):
    def test_help_lists_commands(self):
        r = self.lab("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        for cmd in ("setup", "tunnel", "login", "proxy", "approvals", "doctor"):
            self.assertIn(cmd, r.stdout)

    def test_stdlib_only(self):
        tree = ast.parse(LAB.read_text())
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertEqual(mods - set(sys.stdlib_module_names), set())

    def test_executable_with_shebang(self):
        self.assertTrue(LAB.stat().st_mode & stat.S_IXUSR)
        self.assertTrue(LAB.read_text().startswith("#!/usr/bin/env python3\n"))

    def test_works_through_symlink(self):
        link = self.bin / "lab"
        link.symlink_to(LAB)
        r = subprocess.run([str(link), "--help"], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)


class TestAC2Setup(LabTest):
    def oc_json(self):
        return self.home / ".config/opencode/opencode.json"

    def test_version_mismatch(self):
        r = self.lab("setup", STUB_OC_VERSION="1.0.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"npm i -g opencode-ai@{PINNED}", r.stdout + r.stderr)
        self.assertFalse((self.home / ".config").exists(), "nothing is written on a mismatch")

    def test_opencode_missing(self):
        (self.bin / "opencode").unlink()
        r = self.lab("setup")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"npm i -g opencode-ai@{PINNED}", r.stdout + r.stderr)

    def test_first_run_then_unchanged(self):
        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.oc_json().read_bytes(), TEMPLATE.read_bytes())
        oc = json.loads(self.oc_json().read_text())
        self.assertEqual((oc["share"], oc["autoupdate"]), ("disabled", False))
        env = (self.home / ".config/lab/env").read_text()
        self.assertIn("export OPENCODE_ENABLE_EXA=1", env)
        bashrc = self.home / ".bashrc"
        self.assertEqual(sum("/.config/lab/env" in line for line in bashrc.read_text().splitlines()), 1)
        files = [self.oc_json(), self.home / ".config/lab/env", bashrc]
        before = [(f.stat().st_mtime_ns, f.read_bytes()) for f in files]

        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("lab setup: unchanged", r.stdout)
        self.assertNotIn("written", r.stdout)
        self.assertEqual([(f.stat().st_mtime_ns, f.read_bytes()) for f in files], before)
        self.assertEqual(list(self.oc_json().parent.glob("*.bak.*")), [])

    def test_existing_bashrc_kept(self):
        (self.home / ".bashrc").write_text("alias ll='ls -l'\n")
        self.lab("setup")
        self.lab("setup")
        lines = (self.home / ".bashrc").read_text().splitlines()
        self.assertEqual(lines[0], "alias ll='ls -l'")
        self.assertEqual(sum("/.config/lab/env" in line for line in lines), 1)

    def test_backup_of_different_file(self):
        self.oc_json().parent.mkdir(parents=True)
        self.oc_json().write_text('{"model": "other/model"}\n')
        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        baks = list(self.oc_json().parent.glob("opencode.json.bak.*"))
        self.assertEqual(len(baks), 1)
        self.assertRegex(baks[0].name, r"^opencode\.json\.bak\.\d{8}T\d{6}Z$")
        self.assertEqual(baks[0].read_text(), '{"model": "other/model"}\n')
        self.assertEqual(self.oc_json().read_bytes(), TEMPLATE.read_bytes())
        self.lab("setup")
        self.assertEqual(len(list(self.oc_json().parent.glob("opencode.json.bak.*"))), 1)


class TestProxy(LabTest):
    """The proxy overwrites Authorization with a refreshed token, or answers 401."""

    def start(self, token_ok=True):
        handler = type("G", (GatewayStub,), {"token_ok": token_ok})
        gw = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        gw.token_calls, gw.upstream = [], []
        threading.Thread(target=gw.serve_forever, daemon=True).start()
        self.addCleanup(gw.server_close)
        self.addCleanup(gw.shutdown)
        url = f"http://127.0.0.1:{gw.server_address[1]}"
        self.config(gateway_url=url, issuer=f"{url}/realms/contoso")
        tok = self.home / ".config/lab/token.json"
        tok.write_text(json.dumps({"issuer": f"{url}/realms/contoso", "client_id": "lab-cli", "user": "marta",
                                   "refresh_token": "r1", "refresh_expires_at": int(time.time()) + 1800}))
        tok.chmod(0o600)
        port = int(self.closed_port().rsplit(":", 1)[1].strip("/"))
        proc = subprocess.Popen([sys.executable, str(LAB), "proxy", "--port", str(port)], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def stop():
            proc.terminate()
            proc.communicate(timeout=10)
        self.addCleanup(stop)
        self.assertIn(b"lab proxy: 127.0.0.1:", proc.stdout.readline())
        return gw, port, tok

    def post(self, port, **extra):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/v1/chat/completions", body=b'{"model": "coder"}',
                  headers={"Authorization": "Bearer client-key", "Content-Type": "application/json", **extra})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r, body

    def test_overwrites_authorization_and_refreshes(self):
        gw, port, tok = self.start()
        r, body = self.post(port)
        self.assertEqual(r.status, 200, body)
        self.assertEqual(body, b"".join(SSE_PARTS))
        self.assertEqual(gw.upstream, [("/v1/chat/completions", ["Bearer a2"], b'{"model": "coder"}')])
        self.assertEqual(gw.token_calls, [{"grant_type": ["refresh_token"], "client_id": ["lab-cli"],
                                           "refresh_token": ["r1"]}])
        self.assertEqual(json.loads(tok.read_text())["refresh_token"], "r2", "rotated token kept")
        self.assertEqual(tok.stat().st_mode & 0o777, 0o600)
        self.post(port)
        self.assertEqual(len(gw.token_calls), 1, "a fresh access token is reused")

    def test_browser_and_foreign_host_refused(self):
        gw, port, _ = self.start()
        for extra in ({"Origin": "http://evil.test"}, {"Sec-Fetch-Mode": "no-cors"},
                      {"Host": f"evil.test:{port}"}):
            r, body = self.post(port, **extra)
            self.assertEqual(r.status, 403, (extra, body))
        self.assertEqual(gw.upstream, [], "the token never leaves for a browser or a rebound name")
        self.assertEqual(self.post(port)[0].status, 200, "control: the same request without them")

    def test_failed_refresh_401(self):
        gw, port, _ = self.start(token_ok=False)
        r, body = self.post(port)
        self.assertEqual(r.status, 401, body)
        self.assertIn("run lab login", json.loads(body)["error"]["message"])
        self.assertEqual(gw.upstream, [], "nothing reaches the gateway without a token")


class RunnerStub(GatewayStub):
    """Keycloak's token endpoint plus a /mcp with a session, which answers tools/call from `answers`."""
    sse = False

    def do_POST(self):  # noqa: N802 (stdlib name)
        if self.path == TOKEN_PATH:
            return super().do_POST()
        msg = json.loads(self.rfile.read(int(self.headers["content-length"])))
        sid, method = self.headers.get("mcp-session-id"), msg["method"]
        if self.path != "/mcp" or self.headers.get("authorization") != "Bearer a2" or (sid != "s1") != (method == "initialize"):
            return self.send(400, b"{}")
        if method == "notifications/initialized":
            return self.send(202, b"")
        result = INIT_RESULT
        if method == "tools/call":
            call = (msg["params"]["name"], msg["params"]["arguments"])
            self.server.calls.append(call)
            if call[0] not in self.server.answers:  # the connection drops without an answer
                self.close_connection = True
                return None
            text, err = self.server.answers[call[0]]
            result = {"content": [{"type": "text", "text": text}], "isError": err}
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        body = (f"event: message\ndata: {body}\n\n" if self.sse else body).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream" if self.sse else "application/json")
        self.send_header("mcp-session-id", "s1")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestApprovals(LabTest):
    """Listing and deciding workflow approvals with the `lab login` session, no proxy running."""
    ROW = {"id": "1a2b3c4d", "workflow": "leave-request", "requester": "marta", "text": "Leave for marta\nfrom 2027-02-01",
           "since": 1798192800}

    def start(self, answers, session=True, **attrs):
        gw = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("R", (RunnerStub,), attrs))
        gw.token_calls, gw.calls, gw.answers = [], [], answers
        threading.Thread(target=gw.serve_forever, daemon=True).start()
        self.addCleanup(gw.server_close)
        self.addCleanup(gw.shutdown)
        url = f"http://127.0.0.1:{gw.server_address[1]}"
        self.config(gateway_url=url)
        if session:
            (self.home / ".config/lab/token.json").write_text(json.dumps(
                {"issuer": f"{url}/realms/contoso", "user": "luis", "refresh_token": "r1"}))
        return gw

    def test_lists_what_waits(self):
        for sse in (False, True):
            gw = self.start({"list_pending_approvals": (json.dumps([self.ROW]), False)}, sse=sse)
            r = self.lab("approvals")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex(r.stdout, r"1a2b3c4d  leave-request  asked by marta  2026-12-2\d \d\d:\d\d\n")
            self.assertIn("    Leave for marta\n    from 2027-02-01\n", r.stdout)
            self.assertEqual(gw.calls, [("list_pending_approvals", {})])
        self.start({"list_pending_approvals": ("[]", False)})
        self.assertIn("No workflow run waits", self.lab("approvals").stdout)

    def test_a_request_cant_rewrite_the_terminal(self):
        self.start({"list_pending_approvals": (json.dumps([{**self.ROW, "text": "one day\x1b[2K\rtwo"}]), False)})
        r = subprocess.run([sys.executable, str(LAB), "approvals"], env=self.env, capture_output=True, timeout=30)
        self.assertIn(b"one day", r.stdout)
        self.assertFalse(b"\x1b" in r.stdout or b"\r" in r.stdout, r.stdout)

    def test_decides_one_and_prints_the_result(self):
        gw = self.start({"approve": ("- book (tool book_absence): done", False), "reject": ("Rejected run 1a2b3c4d.", False)})
        for action, result in (("approve", "book (tool book_absence): done"), ("reject", "Rejected run 1a2b3c4d.")):
            r = self.lab("approvals", action, "1a2b3c4d")
            self.assertEqual((r.returncode, result in r.stdout), (0, True), r.stdout + r.stderr)
        self.assertEqual(gw.calls, [("approve", {"id": "1a2b3c4d"}), ("reject", {"id": "1a2b3c4d"})])

    def test_a_refusal_is_printed_and_exits_1(self):
        self.start({"approve": ("You can't decide on your own request", True)})
        r = self.lab("approvals", "approve", "1a2b3c4d")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("You can't decide on your own request", r.stderr)

    def test_no_session_says_run_lab_login(self):
        for kv in ({"session": False}, {"token_ok": False}):
            gw = self.start({}, **kv)
            r = self.lab("approvals")
            self.assertEqual(r.returncode, 1)
            self.assertIn("run lab login", r.stderr)
            self.assertEqual(gw.calls, [])

    def test_an_id_is_needed_to_decide(self):
        gw = self.start({})
        self.assertEqual(self.lab("approvals", "approve").returncode, 2)
        self.assertEqual(gw.calls, [])

    def test_a_lost_answer_says_the_run_may_have_gone_on(self):
        self.start({})
        r = self.lab("approvals", "approve", "1a2b3c4d")
        self.assertEqual(r.returncode, 1)
        self.assertIn("may have gone on", r.stderr)


class TestTemplate(unittest.TestCase):
    """Models via the lab proxy, no client key; lab-tools on, no OAuth, denied."""

    def test_models_through_proxy_without_key(self):
        oc = json.loads(TEMPLATE.read_text())
        lab = oc["provider"]["lab"]
        self.assertEqual(lab["options"], {"baseURL": "http://127.0.0.1:8089/v1"})  # no apiKey: the proxy adds the token
        self.assertEqual(sorted(lab["models"]), sorted(["coder", "fast", "judge", "workflow-team-absences", *(a.stem for a in AGENTS)]))

    def test_lab_tools_enabled_without_oauth(self):
        oc = json.loads(TEMPLATE.read_text())
        self.assertEqual(oc["mcp"]["lab-tools"], {"type": "remote", "url": "http://127.0.0.1:8089/mcp",
                                                  "enabled": True, "oauth": False})

    def test_lab_tools_off_globally(self):
        oc = json.loads(TEMPLATE.read_text())
        self.assertEqual(oc["permission"], {"lab-tools_*": "deny"})  # OpenCode names MCP tools <server>_<tool>
        self.assertNotIn("tools", oc)  # deprecated in 1.19.5; one way to say it
        self.assertNotIn("agent", oc)  # build and plan keep the global deny


class TestCatalogLinks(LabTest):
    """Catalog agents and skills symlinked into ~/.config/opencode."""

    def links(self):
        return ([(a, self.home / ".config/opencode/agents" / a.name) for a in AGENTS]
                + [(d, self.home / ".config/opencode/skills" / d.name) for d in SKILLS])

    def test_catalog_not_empty(self):
        self.assertTrue(AGENTS and SKILLS, "the test needs at least one agent and one skill")

    def test_links_then_unchanged(self):
        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for src, dst in self.links():
            self.assertTrue(dst.is_symlink(), dst)
            self.assertEqual(dst.resolve(), src.resolve())
        self.assertTrue((self.home / ".config/opencode/skills" / SKILLS[0].name / "SKILL.md").is_file())

        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("lab setup: unchanged", r.stdout)
        for _, dst in self.links():
            self.assertIn(f"~/{dst.relative_to(self.home)}: unchanged", r.stdout)

    def test_stale_link_replaced(self):
        agent, skill = self.links()[0], self.links()[-1]
        for d in (agent[1].parent, skill[1].parent):
            d.mkdir(parents=True)
        for agents, skills in (("catalog/agents", "catalog/skills"), ("clients/opencode/agents", "tenants/contoso/agents/skills"),
                               ("tenants/contoso/agents", "tenants/contoso/agents/skills")):
            for (src, dst), folder in ((agent, agents), (skill, skills)):
                dst.unlink(missing_ok=True)
                dst.symlink_to(self.home / "old-checkout" / folder / src.name)
            r = self.lab("setup")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for src, dst in (agent, skill):
                self.assertEqual(dst.resolve(), src.resolve())

    def test_link_gone_from_catalog_removed(self):
        _, dst = self.links()[0]
        dst.parent.mkdir(parents=True)
        gone = dst.parent / "jira-scout.md"
        gone.symlink_to(self.home / "old-checkout/catalog/agents/jira-scout.md")
        foreign = dst.parent / "mine.md"
        foreign.symlink_to(self.home / "my-agents/mine.md")
        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(gone.is_symlink())
        self.assertIn("jira-scout.md: removed (no longer in the catalog)", r.stdout)
        self.assertTrue(foreign.is_symlink())  # dangling too, but not ours

    def test_foreign_link_left_alone(self):
        _, dst = self.links()[0]
        dst.parent.mkdir(parents=True)
        dst.symlink_to(self.home / "my-agents/mine.md")
        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.readlink(dst), str(self.home / "my-agents/mine.md"))
        self.assertIn("WARN", next(x for x in r.stdout.splitlines() if x.startswith(f"~/{dst.relative_to(self.home)}:")))

    def test_a_users_own_skill_of_the_same_name_left_alone(self):
        src, dst = self.links()[-1]
        dst.parent.mkdir(parents=True)
        dst.symlink_to(self.home / "agents/skills" / src.name)
        r = self.lab("setup")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.readlink(dst), str(self.home / "agents/skills" / src.name))

    def test_real_file_and_dir_left_alone(self):
        links = self.links()
        (_, agent_dst), (_, skill_dst) = links[0], links[len(AGENTS)]
        agent_dst.parent.mkdir(parents=True)
        agent_dst.write_text("my own agent\n")
        (skill_dst / "SKILL.md").parent.mkdir(parents=True)
        (skill_dst / "SKILL.md").write_text("my own skill\n")
        for _ in range(2):
            r = self.lab("setup")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for dst in (agent_dst, skill_dst):
                line = next(x for x in r.stdout.splitlines() if x.startswith(f"~/{dst.relative_to(self.home)}:"))
                self.assertIn("WARN", line)
        self.assertIn("lab setup: unchanged", r.stdout)
        self.assertFalse(agent_dst.is_symlink() or skill_dst.is_symlink())
        self.assertEqual(agent_dst.read_text(), "my own agent\n")
        self.assertEqual((skill_dst / "SKILL.md").read_text(), "my own skill\n")


class TestAC3Tunnel(LabTest):
    def test_up_status_down(self):
        self.config(ssh_target="me@vm.test")
        r = self.lab("tunnel", "status")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        r = self.lab("tunnel", "up")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        up = [c for c in (self.home / "ssh.calls").read_text().splitlines() if " -M " in f" {c} "]
        self.assertEqual(len(up), 1)
        for part in ("-N", "-f", "-S", "-L 8080:127.0.0.1:30080", "-L 8081:127.0.0.1:30081",
                     "ExitOnForwardFailure=yes"):
            self.assertIn(part, up[0])
        self.assertTrue(up[0].endswith(" me@vm.test"), up[0])
        self.assertEqual(self.lab("tunnel", "status").returncode, 0)
        r = self.lab("tunnel", "up")
        self.assertEqual(r.returncode, 0)
        self.assertIn("already up", r.stdout)
        self.assertEqual(self.lab("tunnel", "down").returncode, 0)
        self.assertEqual(self.lab("tunnel", "status").returncode, 1)
        self.assertEqual(self.lab("tunnel", "down").returncode, 0, "down is idempotent")

    def test_missing_target(self):
        for cfg in (None, {}, {"ssh_target": "-oProxyCommand=x"}):
            if cfg is not None:
                self.config(**cfg)
            r = self.lab("tunnel", "up")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("ssh_target=", r.stdout + r.stderr)
        self.assertFalse((self.home / "ssh.calls").exists(), "ssh is never called without a target")


class TestAC4Doctor(LabTest):
    def ready(self, models=("coder", "fast", "judge"), mcp="json"):
        """A laptop where everything works: setup done, tunnel up, gateway + public endpoint stubbed."""
        url = self.serve(models, mcp)
        self.config(**self.cfg(url))
        self.assertEqual(self.lab("setup").returncode, 0)
        self.assertEqual(self.lab("tunnel", "up").returncode, 0)
        tok = self.home / ".config/lab/token.json"
        tok.write_text(json.dumps({"issuer": "x", "user": "marta", "refresh_token": "r1",
                                   "refresh_expires_at": int(time.time()) + 1800}))
        tok.chmod(0o600)
        return url

    def cfg(self, url, **kv):
        """The stub also stands in for a running `lab proxy` (doctor only checks that it listens)."""
        return {"ssh_target": "me@vm.test", "gateway_url": url, "code_url": f"{url}/", "auth_host": "auth.test",
                "proxy_port": url.rsplit(":", 1)[1], **kv}

    def doctor(self, **env):
        r = self.lab("doctor", **{"OPENCODE_ENABLE_EXA": "1", **env})
        lines = [line for line in r.stdout.splitlines() if line.split(" ", 1)[0] in ("PASS", "WARN", "FAIL")]
        return r, lines

    def assert_fail(self, r, lines, check, fix):
        self.assertEqual(r.returncode, 1, r.stdout)
        failed = [line for line in lines if line.startswith("FAIL")]
        self.assertEqual(len(failed), 1, r.stdout)
        self.assertIn(check, failed[0])
        out = r.stdout.splitlines()
        nxt = out[out.index(failed[0]) + 1]
        self.assertTrue(nxt.strip().startswith("fix:"), r.stdout)
        self.assertIn(fix, nxt)

    def test_all_pass(self):
        self.ready()
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(len(lines), 8, r.stdout)
        self.assertTrue(all(line.startswith("PASS") for line in lines), r.stdout)

    def test_model_missing(self):
        self.ready(models=("coder", "fast"))
        r, lines = self.doctor()
        self.assert_fail(r, lines, "judge", "")

    def test_tunnel_down(self):
        self.ready()
        self.lab("tunnel", "down")
        r, lines = self.doctor()
        self.assert_fail(r, lines, "tunnel", "lab tunnel up")

    def test_api_lab_needs_no_tunnel(self):
        """The default gateway is api.lab: no ssh_target, no tunnel, and doctor still passes."""
        url = self.ready()
        cfg = self.cfg(url)
        del cfg["ssh_target"], cfg["gateway_url"]
        self.config(**cfg)
        self.lab("tunnel", "down")
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(all(line.startswith("PASS") for line in lines), r.stdout)
        self.assertIn("tunnel not needed (gateway https://api.lab.xmunoz.dev)", r.stdout)

    def test_version_mismatch(self):
        self.ready()
        r, lines = self.doctor(STUB_OC_VERSION="1.0.0")
        self.assert_fail(r, lines, "opencode", f"npm i -g opencode-ai@{PINNED}")

    def test_config_drift(self):
        self.ready()
        (self.home / ".config/opencode/opencode.json").write_text("{}\n")
        r, lines = self.doctor()
        self.assert_fail(r, lines, "config", "lab setup")

    def test_exa_missing(self):
        self.ready()
        (self.home / ".config/lab/env").unlink()
        r, lines = self.doctor()
        self.assert_fail(r, lines, "OPENCODE_ENABLE_EXA", "lab setup")

    def test_exa_not_in_shell_warns(self):
        self.ready()
        r = self.lab("doctor")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("WARN", r.stdout)

    def test_checks_go_through_lab_proxy(self):
        """The gateway answers 401 without a token, so doctor calls it the way OpenCode does."""
        url = self.ready()
        self.config(**self.cfg(url, gateway_url=self.closed_port().rstrip("/")))
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(all(line.startswith("PASS") for line in lines), r.stdout)

    def test_proxy_not_running(self):
        url = self.ready()
        self.config(**self.cfg(url, proxy_port=self.closed_port().rstrip("/").rsplit(":", 1)[1]))
        r, lines = self.doctor()
        self.assert_fail(r, lines, "/v1/models", "lab proxy")

    def test_no_session_at_proxy(self):
        url = self.serve(status=401)
        self.config(**self.cfg(url))
        self.assertEqual(self.lab("setup").returncode, 0)
        self.assertEqual(self.lab("tunnel", "up").returncode, 0)
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 1, r.stdout)
        out = r.stdout.splitlines()
        models = next(line for line in out if "/v1/models" in line)
        self.assertTrue(models.startswith("FAIL"), r.stdout)
        self.assertIn("lab login", out[out.index(models) + 1])

    def test_public_endpoint_not_deployed_warns(self):
        url = self.ready()
        self.config(**self.cfg(url, code_url=self.closed_port()))
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual([line.split()[0] for line in lines].count("WARN"), 1, r.stdout)
        self.assertTrue(lines[-1].startswith("WARN"), r.stdout)

    def test_public_endpoint_other_realm_warns(self):
        url = self.ready()
        self.config(**self.cfg(url, code_url=self.serve(realm="lab-admin") + "/"))
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(lines[-1].startswith("WARN") and "not realm contoso" in lines[-1], r.stdout)

    def test_public_endpoint_wrong_redirect_warns(self):
        url = self.ready()
        self.config(**self.cfg(url, auth_host="other.test"))
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(lines[-1].startswith("WARN"), r.stdout)

    def test_not_signed_in(self):
        self.ready()
        (self.home / ".config/lab/token.json").unlink()
        r, lines = self.doctor()
        self.assert_fail(r, lines, "login", "lab login")

    def test_mcp_initialize_json(self):
        self.ready()
        r, lines = self.doctor()
        mcp = [line for line in lines if "MCP initialize" in line]
        self.assertEqual(len(mcp), 1, r.stdout)
        self.assertTrue(mcp[0].startswith("PASS") and "stub-mcp" in mcp[0], r.stdout)

    def test_mcp_initialize_sse(self):
        self.ready(mcp="sse")
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(all(line.startswith("PASS") for line in lines), r.stdout)

    def test_mcp_not_deployed_warns(self):
        self.ready(mcp="404")
        r, lines = self.doctor()
        self.assertEqual(r.returncode, 0, r.stdout)
        mcp = [line for line in lines if "MCP initialize" in line]
        self.assertEqual(len(mcp), 1, r.stdout)
        self.assertTrue(mcp[0].startswith("WARN"), r.stdout)
        self.assertNotIn("FAIL", r.stdout)


if __name__ == "__main__":
    unittest.main()
