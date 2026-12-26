#!/usr/bin/env python3
"""Check CI's eval path without a model call (the eval gate in CI). Stdlib only.

    EVAL_EMPLOYEE_SECRET=… EVAL_HR_SECRET=… python3 tenants/contoso/evals/endpoint/check.py

For each eval identity (ADR 0030): a client-credentials token; GET /v1/models at the eval
endpoint (no completion, no token budget spent); MCP tools/list, which must hold only tools the
identity's realm roles allow in the MCP catalog and at least one per target, with the parameters the catalog gives; one read call
per target (PROBES). Prints one line per check; exits 1 on any failure, 2 without a secret.
The golden sets themselves run from the laptop (tenants/contoso/evals/README.md).
"""

import argparse
import importlib.util
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
REALM = REPO / "platform/identity/keycloak/manifests/realms/contoso.json"  # slice-ok: the eval clients' roles, on the runner
# One cheap read call per MCP target: (tool, arguments). The VM runs main's allowlist, so a probe
# must be a tool main already allows: a PR that adds the tool can't probe it.
PROBES = {
    "atlassian": ("searchConfluence", {"cql": "type = page"}),
    "contoso-hr": ("get_my_absences", {}),
    "web-search": ("web_search", {"query": "Python release notes"}),
}
# Targets the eval path doesn't call: the workflows server is a person's approval queue, served by a component
# the eval endpoint needn't run.
SKIPPED = {"workflows"}
OPEN = urllib.request.build_opener().open

_spec = importlib.util.spec_from_file_location("ci_proxy", REPO / "tenants/contoso/evals/ci_proxy.py")
ci = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci)
_spec = importlib.util.spec_from_file_location("catalog_mcp", REPO / "platform/catalog/mcp.py")
MCP = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MCP)


def catalog():
    """{tool: (target, roles)} from the MCP catalog and tenants/contoso/roles.yaml; a linkedAccount or service server's tools
    are only its hosted agents' (the gateway refuses them to an eval identity), so not listed."""
    return {t["name"]: (s["target"], set(t["roles"])) for s in MCP.load_all() if not MCP.agent_only(s) for t in s["tools"]}


def saas_params():
    """{tool: {parameter: optional?}} of the catalog's SaaS servers. Our own servers' are compared with their code in a unit
    test: the VM runs main's, so a PR that changes one would fail here."""
    return {t["name"]: {p["name"]: "optional" in p for p in t["params"]}
            for s in MCP.load_all() if not MCP.in_cluster(s) for t in s["tools"] if "params" in t}


def params_off(listed, known):
    """How the catalog's parameters differ from the servers' own tools/list: one text per tool that does. The catalog may
    require one the server doesn't (getConfluenceContent takes an id or an address: a call with neither is no use)."""
    for t in listed:
        schema, mine = t.get("inputSchema") or {}, known.get(t["name"])
        if mine is None:
            continue
        has, needs = set(schema.get("properties") or {}), set(schema.get("required") or [])
        if set(mine) - has or needs - {n for n, optional in mine.items() if not optional}:
            yield f"{t['name']} takes {', '.join(sorted(has)) or 'nothing'} (required: {', '.join(sorted(needs)) or 'none'})"


def roles(identity):
    users = json.loads(REALM.read_text(encoding="utf-8"))["users"]
    return next({g.strip("/") for g in u.get("groups", [])} | set(u.get("realmRoles", []))
                for u in users if u["username"] == f"service-account-eval-ci-{identity}")


def request(url, token, body=None, session=None):
    """(status, headers, text) of one request; a JSON body is POSTed as MCP expects."""
    headers = {"authorization": f"Bearer {token}", "accept": "application/json, text/event-stream"}
    if body is not None:
        headers["content-type"] = "application/json"
    if session:
        headers["mcp-session-id"] = session
    req = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None, headers)
    try:
        with OPEN(req, timeout=60) as r:
            return r.status, r.headers, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode(errors="replace")


def rpc(text):
    """The JSON-RPC message in a JSON or SSE body."""
    data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
    return json.loads(data[-1] if data else text or "{}")


class Mcp:
    def __init__(self, url, token):
        self.url, self.token, self.id = url, token, 0
        init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "eval-check", "version": "0"}}
        status, headers, text = request(url, token, self.msg("initialize", init))
        if status != 200:
            raise RuntimeError(f"initialize: HTTP {status} {text[:200]}")
        self.session = headers.get("mcp-session-id")
        request(url, token, {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.session)

    def msg(self, method, params):
        self.id += 1
        return {"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}

    def call(self, method, params):
        status, _, text = request(self.url, self.token, self.msg(method, params), self.session)
        if status != 200:
            raise RuntimeError(f"{method}: HTTP {status} {text[:200]}")
        m = rpc(text)
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error']}")
        return m.get("result") or {}


def check(identity, a, tools):
    """Yield (ok, line) for one identity."""
    who = f"eval-ci-{identity}"
    try:
        token = ci.ClientCredentials(a.issuer, who, ci.secret(identity)).get()
    except ci.lab.LoginRequired as e:
        yield False, f"{who}: token refused: {e.__cause__}"
        return
    yield True, f"{who}: token"
    status, _, text = request(f"{a.eval_url}/v1/models", token)
    models = {m.get("id") for m in (json.loads(text).get("data") or [])} if status == 200 else set()
    yield bool(models), f"{who}: GET /v1/models → {status}, {', '.join(sorted(models)) or text[:200]}"
    try:
        mcp = Mcp(f"{a.eval_url}/mcp", token)
        entries = mcp.call("tools/list", {}).get("tools", [])
        listed = {t["name"] for t in entries}
    except (RuntimeError, OSError, ValueError) as e:
        yield False, f"{who}: MCP {e}"
        return
    mine = roles(identity)
    allowed = {n for n, (_, r) in tools.items() if r & mine}
    extra = sorted(listed - allowed)
    yield not extra, f"{who}: tools/list {len(listed)} tool(s)" + (f", not allowed: {', '.join(extra)}" if extra else "")
    off = list(params_off(entries, saas_params()))
    yield not off, f"{who}: the catalog's parameters of SaaS tools are the servers'" + (f", but {'; '.join(off)}" if off else "")
    for target in sorted({tools[n][0] for n in allowed} - SKIPPED):
        if not {n for n in listed if tools.get(n, ("",))[0] == target}:
            yield False, f"{who}: {target}: no tool listed (target unreachable?)"
            continue
        name, args = PROBES[target]
        try:
            result = mcp.call("tools/call", {"name": name, "arguments": args})
        except (RuntimeError, OSError, ValueError) as e:
            yield False, f"{who}: {target}: {name} {e}"
            continue
        text = " ".join(" ".join(c.get("text", "") for c in result.get("content", [])).split())
        # An error in full (it says what to fix); a result only its start (it is real data).
        err = result.get("isError")
        yield not err, f"{who}: {target}: {name} {'error' if err else 'ok'}: {text[:600] if err else text[:120]}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--issuer", default=ci.ISSUER)
    p.add_argument("--eval-url", default=ci.EVAL_URL)
    a = p.parse_args(argv)
    missing = [f"EVAL_{i.upper()}_SECRET" for i in ci.IDENTITIES if not ci.secret(i)]
    if missing:
        print(f"error: {', '.join(missing)} not set", file=sys.stderr)
        return 2
    tools, failed = catalog(), 0
    for identity in ci.IDENTITIES:
        for ok, line in check(identity, a, tools):
            print(("ok   " if ok else "FAIL ") + line, flush=True)
            failed += not ok
    print(f"\n{'all passed' if not failed else f'{failed} failed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
