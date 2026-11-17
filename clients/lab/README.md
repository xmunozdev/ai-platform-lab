# `lab`: the laptop harness

One command per step of the laptop's path to the lab (ADR 0017): set up OpenCode, open the SSH
tunnel, check everything. `lab.py` is Python 3.10+ with the standard library only; WSL only.

It's **convenience, not control** (ADR 0003): every rule (aliases, egress, auth) is enforced on
the VM. A laptop without `lab` gets nothing extra, and `lab` can't bypass the gateway.

## Install (once)

From the repo root in WSL:

```bash
mkdir -p ~/.local/bin && ln -sf "$PWD/clients/lab/lab.py" ~/.local/bin/lab
```

`~/.local/bin` is on Ubuntu's default `PATH` once it exists (open a new shell). The symlink
follows the checkout, so `git pull` updates `lab`.

## Local config (never in Git)

`~/.config/lab/config`, one `key=value` per line, `#` for comments:

| Key | Default | Use |
|---|---|---|
| `ssh_target` | none (required for `tunnel`) | your own SSH login on the VM, e.g. `me@vm` or a `~/.ssh/config` host |
| `gateway_url` | `http://localhost:8080` | where `doctor` asks for `/v1/models` and `/mcp` |
| `code_url` | `https://code.lab.xmunoz.dev/` | hosted OpenCode web (#81, #82) |
| `auth_host` | `auth.lab.xmunoz.dev` | where `code_url` must redirect to (Keycloak) |
| `issuer` | `https://<auth_host>/realms/contoso` | realm `lab login` and `lab proxy` use |
| `login_user` | `marta` | default user for `lab login` |
| `proxy_port` | `8089` | where `lab proxy` listens; the OpenCode template uses 8089 |

## Commands

| Command | What it does |
|---|---|
| `lab setup` | Checks `opencode --version` against `clients/opencode/VERSION`; on a mismatch prints the `npm i -g opencode-ai@<v>` command and exits 1 without writing anything. Writes `~/.config/opencode/opencode.json` from `clients/opencode/opencode.json.example` (sharing and auto-update off); a different existing file is renamed `opencode.json.bak.<UTC timestamp>` first. Writes `~/.config/lab/env` (`export OPENCODE_ENABLE_EXA=1`, OpenCode's web search) and adds one line to `~/.bashrc` that sources it. `lab` owns `~/.config/lab/env`: put your own settings elsewhere. Symlinks each `catalog/agents/*.md` into `~/.config/opencode/agents/` and each `catalog/skills/<name>/` (with a `SKILL.md`) into `~/.config/opencode/skills/` (#116); a link to the same catalog entry in another checkout is replaced; any other link, file or directory of the same name is left alone with a `WARN`. A second run prints `lab setup: unchanged`. |
| `lab tunnel up` | `ssh -f -N -M -S ~/.config/lab/tunnel.sock -o ExitOnForwardFailure=yes -L 8080:127.0.0.1:30080 -L 8081:127.0.0.1:30081 <ssh_target>`: the gateway on `localhost:8080`, the Keycloak admin console (#79) on `localhost:8081`. Does nothing if it's already up. |
| `lab tunnel status` | Exit 0 if the tunnel is up, 1 if down (`ssh -O check`). All `tunnel` commands exit 2 when `ssh_target` is missing. |
| `lab tunnel down` | Closes it (`ssh -O exit`); fine if it's already down. |
| `lab login [--user U]` | Auth code + PKCE S256 with public client `lab-cli`: opens the browser (and prints the URL, for WSL without a browser opener) with `login_hint`, takes the redirect on `http://127.0.0.1:<free port>/cb`, checks `state`, and stores the refresh token in `~/.config/lab/token.json` (directory 0700, file 0600, atomic write). `--user` also forces a fresh login, so the browser's SSO cookie can't reuse the last user. Prints the user and session end, never a token. |
| `lab proxy [--port P]` | Foreground HTTP proxy on `127.0.0.1:8089` to `gateway_url`, for every method, streaming responses as they arrive (SSE). Overwrites `Authorization` with `Bearer <access token>`; the access token lives in memory and is refreshed when under 30 s remain (the rotated refresh token is saved). No session, or a refresh that fails → 401 `run lab login`, and nothing reaches the gateway. Requests with an `Origin` or `Sec-Fetch-*` header (what browsers send) or a foreign `Host` (DNS rebinding) get 403, so a web page can't borrow the token. After `lab login` the proxy drops its cached access token. |
| `lab doctor` | One `PASS`/`WARN`/`FAIL` line per check, a `fix:` line under each FAIL, exit 1 on any FAIL. |

`lab doctor` checks, in order:

1. OpenCode version = `clients/opencode/VERSION`.
2. `~/.config/opencode/opencode.json` equals the template (same JSON). Hand edits FAIL here and
   `lab setup` replaces them, keeping a backup.
3. Web search: `~/.config/lab/env` and its `~/.bashrc` line exist (FAIL if not), and
   `OPENCODE_ENABLE_EXA=1` is in the current shell (WARN if not: open a new shell).
4. The tunnel is up.
5. Signed in: `token.json` exists and its session hasn't expired (FAIL, fix `lab login`); WARN if
   the file is readable by others or nothing listens on `proxy_port`. Shows user and session end.
6. `GET <gateway_url>/v1/models` lists `coder`, `fast` and `judge` (never through an HTTP proxy).
7. An MCP `initialize` (JSON-RPC `POST <gateway_url>/mcp`, JSON or SSE answer) returns a
   `protocolVersion` (#116). WARN, not FAIL, until the gateway's `/mcp` (#114) is deployed.
8. `<code_url>` answers with a valid certificate and redirects (same-host hops allowed, e.g.
   `/oauth2/start`) to `<auth_host>`. Always WARN, never FAIL, until #82 is deployed.

## Tests

`clients/lab/test_lab.py` (unittest) runs `lab.py` with a fake `HOME`, stub `opencode` and
`ssh` scripts on `PATH` and local stub HTTP servers (gateway, Keycloak token endpoint): no network,
no cluster.
`scripts/tests/run.sh` runs it, so CI `check` does too:

```bash
python3 -m unittest discover -s clients/lab -p 'test_*.py'
```

## Session limits and trust

The refresh token is bound to the Keycloak SSO session (`lab-cli` has no `offline_access`): it
lives 30 min without use and 10 h at most, like a browser login. The proxy refreshes only when a
request needs it, never in the background, so those limits hold. Run `lab login` again when the
proxy answers 401.

Any process on the laptop can call `127.0.0.1:8089` as you: the same trust as `az login`'s token
cache. The gateway (#22) is the control; the proxy only carries the token.

## Later

`lab sync` takes the catalog from the
registry instead of the repo (Phase 7).
