# `lab`: the laptop harness

`clients/lab/lab.py` (Python 3.10+, stdlib, WSL; ADR 0017). Convenience, not control: every
rule is enforced on the VM. Install: see the root README.

| Command | What it does |
|---|---|
| `lab setup` | Checks OpenCode = `clients/opencode/VERSION`; writes `~/.config/opencode/opencode.json` from the template (backs up a different one); enables web search (`~/.config/lab/env`); links `clients/opencode/agents` (generated) and `tenants/contoso/agents/skills`. Idempotent. |
| `lab tunnel up\|status\|down` | SSH tunnel: `localhost:8080` → gateway, `localhost:8081` → Keycloak. Optional: a fallback path (the console is at `auth.lab/admin`). |
| `lab login [--user U]` | Realm `contoso`, client `lab-cli`, PKCE; refresh token in `~/.config/lab/token.json` (0600). Default user `marta`. |
| `lab proxy [--port P]` | `127.0.0.1:8089` → gateway (`https://api.lab.xmunoz.dev`, or `gateway_url`), adds a fresh access token to every call. No session → 401 "run lab login". Rejects browser requests (Origin, `Sec-Fetch-*`, foreign Host). |
| `lab approvals [approve\|reject <id>]` | Lists the workflow runs waiting for the signed-in user, or decides one: the runner checks the role and that it isn't your own request, and the steps after it run as you. Uses the `lab login` session, no `lab proxy`. Exit 1 on a refusal. |
| `lab doctor` | PASS/WARN/FAIL per check (OpenCode pin, config, web search, tunnel (only when `gateway_url` is localhost), login, `/v1/models` and MCP `initialize` through `lab proxy` (the gateway needs a token), `code.lab` login redirect), with a `fix:` line. |

Config `~/.config/lab/config` (`key=value`): `ssh_target` (for `lab tunnel`), `gateway_url`
(`http://localhost:8080` to use the tunnel),
`code_url`, `auth_host`, `issuer`, `login_user`, `proxy_port`.

The session follows Keycloak: 30 min idle, 10 h max; then `lab login` again. Any local process
can use the proxy as you (same trust as `az login`'s cache). Tests: `test_lab.py` (no network).
