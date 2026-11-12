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

## Commands

| Command | What it does |
|---|---|
| `lab setup` | Checks `opencode --version` against `clients/opencode/VERSION`; on a mismatch prints the `npm i -g opencode-ai@<v>` command and exits 1 without writing anything. Writes `~/.config/opencode/opencode.json` from `clients/opencode/opencode.json.example` (sharing and auto-update off); a different existing file is renamed `opencode.json.bak.<UTC timestamp>` first. Writes `~/.config/lab/env` (`export OPENCODE_ENABLE_EXA=1`, OpenCode's web search) and adds one line to `~/.bashrc` that sources it. `lab` owns `~/.config/lab/env`: put your own settings elsewhere. Symlinks each `catalog/agents/*.md` into `~/.config/opencode/agents/` and each `catalog/skills/<name>/` (with a `SKILL.md`) into `~/.config/opencode/skills/` (#116); a link to the same catalog entry in another checkout is replaced; any other link, file or directory of the same name is left alone with a `WARN`. A second run prints `lab setup: unchanged`. |
| `lab tunnel up` | `ssh -f -N -M -S ~/.config/lab/tunnel.sock -o ExitOnForwardFailure=yes -L 8080:127.0.0.1:30080 -L 8081:127.0.0.1:30081 <ssh_target>`: the gateway on `localhost:8080`, the Keycloak admin console (#79) on `localhost:8081`. Does nothing if it's already up. |
| `lab tunnel status` | Exit 0 if the tunnel is up, 1 if down (`ssh -O check`). All `tunnel` commands exit 2 when `ssh_target` is missing. |
| `lab tunnel down` | Closes it (`ssh -O exit`); fine if it's already down. |
| `lab doctor` | One `PASS`/`WARN`/`FAIL` line per check, a `fix:` line under each FAIL, exit 1 on any FAIL. |

`lab doctor` checks, in order:

1. OpenCode version = `clients/opencode/VERSION`.
2. `~/.config/opencode/opencode.json` equals the template (same JSON). Hand edits FAIL here and
   `lab setup` replaces them, keeping a backup.
3. Web search: `~/.config/lab/env` and its `~/.bashrc` line exist (FAIL if not), and
   `OPENCODE_ENABLE_EXA=1` is in the current shell (WARN if not: open a new shell).
4. The tunnel is up.
5. `GET <gateway_url>/v1/models` lists `coder`, `fast` and `judge` (never through an HTTP proxy).
6. An MCP `initialize` (JSON-RPC `POST <gateway_url>/mcp`, JSON or SSE answer) returns a
   `protocolVersion` (#116). WARN, not FAIL, until the gateway's `/mcp` (#114) is deployed.
7. `<code_url>` answers with a valid certificate and redirects (same-host hops allowed, e.g.
   `/oauth2/start`) to `<auth_host>`. Always WARN, never FAIL, until #82 is deployed.

## Tests

`clients/lab/test_lab.py` (unittest) runs `lab.py` with a fake `HOME`, stub `opencode` and
`ssh` scripts on `PATH` and a local stub HTTP server: no network, no cluster.
`scripts/tests/run.sh` runs it, so CI `check` does too:

```bash
python3 -m unittest discover -s clients/lab -p 'test_*.py'
```

## Later

`lab login` and a local token proxy (Phase 5, #21); `lab sync` takes the catalog from the
registry instead of the repo (Phase 7).
