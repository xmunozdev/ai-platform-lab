# OpenCode client config

`opencode.json.example` points OpenCode at **one model endpoint and one MCP endpoint: the gateway**.
No provider keys or per-tool credentials live on the laptop.

## Path

OpenCode → `lab proxy` on `127.0.0.1:8089` (adds `Authorization: Bearer <contoso access token>`) →
laptop `localhost:8080` → SSH tunnel → VM `127.0.0.1:30080` (NodePort `lab-gateway-nodeport`,
loopback only) → agentgateway proxy `lab-gateway` → alias → provider (#51, ADR 0012). The gateway
has no public port; the tunnel rides on your own SSH login.

## Setup

Use the `lab` harness (`clients/lab/README.md`, ADR 0017). Once, from the repo root in WSL:

```bash
mkdir -p ~/.local/bin && ln -sf "$PWD/clients/lab/lab.py" ~/.local/bin/lab
mkdir -p ~/.config/lab && echo 'ssh_target=<you>@<vm>' >>~/.config/lab/config
```

Use your own SSH user on the VM. The deploy key can't do this, because it is `restrict`ed to a
forced command and can't forward ports. Then:

```bash
lab setup
```
```bash
lab tunnel up
```
```bash
lab login
```
```bash
lab proxy
```

Leave `lab proxy` running in its own terminal, then in another:

```bash
lab doctor
```

- `lab setup` checks OpenCode against the pin in `VERSION` (install it with
  `npm i -g opencode-ai@$(cat clients/opencode/VERSION)`), copies `opencode.json.example` to
  `~/.config/opencode/opencode.json` (sharing and auto-update off), turns on web search
  (`OPENCODE_ENABLE_EXA=1`) and symlinks `catalog/agents/*.md` and `catalog/skills/*/` into
  `~/.config/opencode/agents/` and `~/.config/opencode/skills/`.
- `lab tunnel up` runs, in the background, the equivalent of
  `ssh -N -L 8080:127.0.0.1:30080 -L 8081:127.0.0.1:30081 <you>@<vm>`.
- `lab doctor` checks, among other things, that `curl -s http://localhost:8080/v1/models` lists
  `coder`, `fast` and `judge`, and that an MCP `initialize` on `http://localhost:8080/mcp` answers.

- `lab login` signs you in to realm `contoso` as Marta (`--user ana` for another); `lab proxy`
  adds her access token to every model and MCP call. OpenCode itself holds no key.

Then start `opencode`. Without `lab proxy` running OpenCode can't reach the gateway; when the
session ends (30 min idle, 10 h max) the proxy answers 401 "run lab login".

Until the gateway validates the token (#22), the SSH tunnel and the gateway's ingress policy
are the boundary.

| Alias | Use | Served by (`platform/agentgateway/README.md`) |
|---|---|---|
| `coder` | default model; **use this one for OpenCode work** | Gemini Flash |
| `fast` | `small_model` (titles, summaries) | Groq gpt-oss-20b |
| `judge` | evals (Phase 9) | Groq gpt-oss-120b |

Groq's free tier allows about 8K tokens per minute per model. OpenCode's system prompt plus its
tools are about that size, so `fast` and `judge` usually fail in an OpenCode session ("request
too large"). They are meant for small requests: `opencode run -m lab/fast "…"`, titles, evals.
They work in multi-turn chats only while the conversation stays small (#67).

## Force a rate limit (for #12)

About 40 quick requests to `fast` go over Groq's free-tier per-minute limit, so the last ones
come back `429` until failover (#11) is in place. Run it with the tunnel open:
```bash
for i in $(seq 1 40); do
  curl -s -o /dev/null -w '%{http_code} ' http://localhost:8080/v1/chat/completions \
    -H 'content-type: application/json' \
    -d '{"model":"fast","max_tokens":16,"messages":[{"role":"user","content":"Reply with one word: ok"}]}'
done; echo
```

## Notes

- `baseURL` must end in `/v1`.
- Agents and skills from `catalog/` are symlinked by `lab setup`, so `git pull` updates them. In
  Phase 7, `lab sync` takes them from the registry instead (ADR 0017).

## Tools: `lab-tools` (#116)

One MCP server, `lab-tools`, is the gateway's `/mcp` (Rovo MCP today, #114; more servers behind
it in Phase 6). `oauth: false` (1.19.5 docs, "Disabling OAuth"): the laptop holds no tool
credential and OpenCode doesn't try an OAuth flow; the gateway injects the credential
(ADR 0019). Its tools are **off for every agent** by default:

```json
"permission": { "lab-tools_*": "deny" }
```

OpenCode 1.19.5 names MCP tools `<server>_<tool>` and leaves out of the model request every tool
whose last matching rule is `deny` (`Permission.disabled`), so `build` and `plan` don't carry the
tool schemas (about 1–2K tokens, which matters on Groq's 8K/min tier). `permission` replaces the
deprecated `tools` map (1.19.5 converts `tools` into `permission` anyway). Only jira-scout (#18)
turns them back on, one allowlisted tool at a time (the last matching rule wins):

```yaml
permission:
  "*": deny
  lab-tools_*: deny
  lab-tools_searchJiraIssuesUsingJql: allow
  # … the rest of platform/rovo-mcp/manifests/tool-allowlist.yaml
```

`catalog/tests/test_agents.py` fails if any other agent enables a `lab-tools` tool, or if
jira-scout enables one outside the gateway's allowlist.
