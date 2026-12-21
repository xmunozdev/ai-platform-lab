#!/usr/bin/env python3
"""CI's eval identity behind a local proxy, in place of `lab proxy`. Stdlib only.

    EVAL_EMPLOYEE_SECRET=… python3 tenants/contoso/evals/ci_proxy.py --identity employee -- python3 tenants/contoso/evals/jira-scout/run.py

Takes a client-credentials token of eval-ci-<identity> (secret from EVAL_<IDENTITY>_SECRET),
serves the lab proxy with it on 127.0.0.1:8089 (the port in OpenCode's config) forwarding to the
public eval endpoint (ADR 0030), runs the command and exits with its code; 2 when the proxy can't
start. tenants/contoso/evals/contoso-hr/run.py starts the same proxy itself.
"""

import argparse
import http.server
import importlib.util
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ISSUER = "https://auth.lab.xmunoz.dev/realms/contoso"
EVAL_URL = "https://auth.lab.xmunoz.dev/eval"  # public-gateway → lab-gateway listener eval
IDENTITIES = ("employee", "hr")

_spec = importlib.util.spec_from_file_location("lab", REPO / "clients/lab/lab.py")
lab = importlib.util.module_from_spec(_spec)  # token_request, make_proxy, jwt_claims
_spec.loader.exec_module(lab)
PORT = int(lab.DEFAULTS["proxy_port"])


class ClientCredentials:
    """An eval client's access token, fetched again shortly before it expires (5 min)."""

    def __init__(self, issuer, client_id, secret):
        self.issuer, self.lock = issuer, threading.Lock()
        self.form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret}
        self.access, self.expires = None, 0.0

    def get(self):
        with self.lock:
            if not self.access or self.expires - time.time() <= lab.REFRESH_MARGIN:
                try:
                    t = lab.token_request(self.issuer, self.form)
                except (OSError, ValueError) as e:
                    raise lab.LoginRequired from e
                self.access, self.expires = t["access_token"], time.time() + int(t.get("expires_in") or 60)
            return self.access


def secret(identity):
    return os.environ.get(f"EVAL_{identity.upper()}_SECRET")


def start(identity, issuer=ISSUER, eval_url=EVAL_URL, port=PORT):
    """Serve the proxy as eval-ci-<identity>; return (subject, stop) or raise SystemExit(message)."""
    tokens = ClientCredentials(issuer, f"eval-ci-{identity}", secret(identity) or "")
    try:
        subject = lab.jwt_claims(tokens.get()).get("preferred_username", "?")
    except lab.LoginRequired as e:
        raise SystemExit(f"client credentials for eval-ci-{identity} refused: {e.__cause__}") from None
    try:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port),
                                              lab.make_proxy({"gateway_url": eval_url}, port, tokens))
    except OSError as e:
        raise SystemExit(f"can't listen on 127.0.0.1:{port} (lab proxy running?): {e}") from None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return subject, lambda: (srv.shutdown(), srv.server_close())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--identity", required=True, choices=IDENTITIES)
    p.add_argument("--issuer", default=ISSUER, help="realm for client credentials")
    p.add_argument("--eval-url", default=EVAL_URL, help="eval endpoint the proxy forwards to")
    p.add_argument("--port", type=int, default=PORT, help=f"proxy port (default {PORT})")
    p.add_argument("command", nargs="+", help="command to run while the proxy serves (after --)")
    a = p.parse_args(argv)
    if not secret(a.identity):
        print(f"error: EVAL_{a.identity.upper()}_SECRET is not set", file=sys.stderr)
        return 2
    try:
        subject, stop = start(a.identity, a.issuer, a.eval_url, a.port)
    except SystemExit as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"ci_proxy: 127.0.0.1:{a.port} as {subject}", file=sys.stderr, flush=True)
    try:
        return subprocess.run(a.command).returncode
    finally:
        stop()


if __name__ == "__main__":
    sys.exit(main())
