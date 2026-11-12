#!/usr/bin/env python3
"""lab: the laptop harness for the AI Platform Lab (ADR 0017). Python 3.10+, standard library only.

  lab setup                 pinned OpenCode check, config from the repo template, web search on,
                            catalog agents and skills linked into OpenCode's config directory
  lab tunnel up|down|status SSH tunnel to the gateway (8080) and Keycloak admin (8081)
  lab doctor                one PASS/WARN/FAIL line per link in the path, exit 1 on any FAIL

Convenience, not control (ADR 0003): every rule is enforced server-side.
Local settings (never in Git) live in ~/.config/lab/config as key=value lines:
  ssh_target=<you>@<vm>     required for `lab tunnel`
  gateway_url, code_url, auth_host   optional overrides of the defaults below
"""
import argparse
import datetime
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
TEMPLATE = REPO / "clients/opencode/opencode.json.example"
VERSION_FILE = REPO / "clients/opencode/VERSION"
CATALOG = REPO / "catalog"
MODELS = ("coder", "fast", "judge")
FORWARDS = ("8080:127.0.0.1:30080", "8081:127.0.0.1:30081")  # gateway NodePort, Keycloak admin NodePort
DEFAULTS = {
    "gateway_url": "http://localhost:8080",
    "code_url": "https://code.lab.xmunoz.dev/",
    "auth_host": "auth.lab.xmunoz.dev",
}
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
    agents = sorted((CATALOG / "agents").glob("*.md"))
    skills = sorted(d.parent for d in (CATALOG / "skills").glob("*/SKILL.md"))
    return ([(a, oc_dir() / "agents" / a.name) for a in agents]
            + [(d, oc_dir() / "skills" / d.name) for d in skills])


def link_catalog() -> list[tuple[str, str]]:
    """Symlink catalog agents and skills; never touch a real file or directory of the same name."""
    results = []
    for src, dst in catalog_links():
        name = f"~/{dst.relative_to(home())}"
        if dst.is_symlink():
            target = Path(os.readlink(dst))
            if target == src:
                results.append((name, "unchanged"))
                continue
            if target.parts[-3:] != src.parts[-3:]:  # not <somewhere>/catalog/<kind>/<name>: not ours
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
    print(f"tunnel: up ({target}): localhost:8080 -> gateway, localhost:8081 -> Keycloak admin")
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
    target = ssh_target(cfg)
    if not target:
        return "FAIL", "tunnel: no ssh_target", f"add ssh_target=<you>@<vm> to {lab_dir() / 'config'}"
    if tunnel_is_up(target):
        return "PASS", f"tunnel up ({target})", None
    return "FAIL", f"tunnel down ({target})", "lab tunnel up"


def check_models(cfg):
    url = cfg["gateway_url"].rstrip("/") + "/v1/models"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send localhost to a proxy
    fix = "lab tunnel up; if it is up, check the gateway (Actions -> Inspect, namespace platform)"
    try:
        with opener.open(url, timeout=5) as r:
            ids = {m.get("id") for m in json.load(r).get("data", [])}
    except (OSError, ValueError, AttributeError) as e:
        return "FAIL", f"GET {url}: {e}", fix
    missing = [m for m in MODELS if m not in ids]
    if missing:
        return "FAIL", f"GET {url}: missing {', '.join(missing)}", fix
    return "PASS", f"GET {url} lists {', '.join(MODELS)}", None


def check_mcp(cfg):
    """An MCP `initialize` on <gateway_url>/mcp answers. WARN-only until #114 is deployed."""
    url = cfg["gateway_url"].rstrip("/") + "/mcp"
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "lab-doctor", "version": "1"}}}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "content-type": "application/json", "accept": "application/json, text/event-stream"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send localhost to a proxy
    try:
        with opener.open(req, timeout=10) as r:
            if r.headers.get_content_type() == "text/event-stream":  # first `data:` line is the answer
                msg = None
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if line.startswith("data:"):
                        msg = json.loads(line[5:])
                        break
            else:
                msg = json.load(r)
    except (OSError, ValueError) as e:
        return "WARN", f"MCP initialize on {url}: {e} (not deployed yet?)", None
    result = msg.get("result") if isinstance(msg, dict) else None
    if not isinstance(result, dict) or not result.get("protocolVersion"):
        return "WARN", f"MCP initialize on {url}: no result in the answer", None
    server = (result.get("serverInfo") or {}).get("name", "?")
    return "PASS", f"MCP initialize on {url}: {server}, protocol {result['protocolVersion']}", None


def check_public(cfg):
    """code.lab answers with a valid certificate and redirects to the auth host. WARN-only (#82)."""
    url, auth = cfg["code_url"], cfg["auth_host"]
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
                tls = "valid certificate" if cfg["code_url"].startswith("https://") else "plain http, no certificate"
                return "PASS", f"{cfg['code_url']} redirects to {auth} ({tls})", None
            if nxt != host:
                return "WARN", f"{cfg['code_url']} redirects to {nxt}, not {auth}", None
        except (OSError, ssl.SSLError) as e:  # URLError, certificate errors, refused, timeouts
            reason = getattr(e, "reason", e)
            return "WARN", f"{cfg['code_url']}: {reason} (not deployed yet?)", None
    return "WARN", f"{cfg['code_url']}: too many redirects", None


def cmd_doctor(_args) -> int:
    cfg = read_config()
    checks = [check_version, check_config, check_exa, lambda: check_tunnel(cfg),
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
    sub = p.add_subparsers(dest="cmd", required=True, metavar="{setup,tunnel,doctor}")
    sub.add_parser("setup", help="check the pinned OpenCode, write its config, turn on web search, link the catalog").set_defaults(fn=cmd_setup)
    t = sub.add_parser("tunnel", help="SSH tunnel to the VM: up, down or status (exit 0 up, 1 down)")
    t.add_argument("action", choices=["up", "down", "status"])
    t.set_defaults(fn=cmd_tunnel)
    sub.add_parser("doctor", help="check every link from laptop to gateway, exit 1 on any FAIL").set_defaults(fn=cmd_doctor)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
