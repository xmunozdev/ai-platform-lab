# OpenCode client config

`opencode.json.example` points OpenCode at **one model endpoint and one MCP endpoint: the gateway**.
No provider keys or per-tool credentials live on the laptop.

## Path

Laptop `localhost:8080` → SSH tunnel → VM `127.0.0.1:30080` (NodePort `lab-gateway-nodeport`,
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
lab doctor
```

- `lab setup` checks OpenCode against the pin in `VERSION` (install it with
  `npm i -g opencode-ai@$(cat clients/opencode/VERSION)`), copies `opencode.json.example` to
  `~/.config/opencode/opencode.json` (sharing and auto-update off) and turns on web search
  (`OPENCODE_ENABLE_EXA=1`).
- `lab tunnel up` runs, in the background, the equivalent of
  `ssh -N -L 8080:127.0.0.1:30080 -L 8081:127.0.0.1:30081 <you>@<vm>`.
- `lab doctor` checks, among other things, that `curl -s http://localhost:8080/v1/models` lists
  `coder`, `fast` and `judge`.

Then start `opencode`.

There is no API key: clients don't authenticate until Phase 5 (JWT from Keycloak). Until then,
the SSH tunnel and the gateway's ingress policy are the boundary.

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
- Agents and skills from `catalog/` get linked into `~/.config/opencode/` by `sync.sh` (Phase 7;
  until then, symlink them by hand).
- The `lab-tools` MCP entry stays disabled until Phase 6 puts tools behind the gateway. Phase 4
  adds the Atlassian MCP server directly.
