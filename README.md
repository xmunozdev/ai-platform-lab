# AI Platform Lab

A miniature enterprise AI platform on one k3s VM, built to learn each layer: model gateway,
identity + OBO, MCP gateway, catalog, agent runtimes, observability, evals. €0, fake data only.

- What's running and who can open it: <https://lab.xmunoz.dev/> (generated, `platform/experience/landing`)
- How it fits together: [`docs/architecture.md`](docs/architecture.md)
- What's next: [`docs/phases.md`](docs/phases.md) · decisions: [`docs/adr/`](docs/adr/) ·
  lessons: [`docs/learning-log.md`](docs/learning-log.md)

## Use it

**Laptop (WSL2), once:**

```bash
mkdir -p ~/.local/bin && ln -sf "$PWD/clients/lab/lab.py" ~/.local/bin/lab
```
```bash
npm i -g opencode-ai@$(cat clients/opencode/VERSION) && lab setup
```

**Each session:**

```bash
lab login
```
```bash
lab proxy        # leave running; adds your token to every call
```
```bash
lab doctor       # one PASS/FAIL line per check, with the fix
```

A manager's waiting workflow approvals, and your runs: "Approvals" in the web chat's left sidebar, or `lab approvals`, then `lab approvals approve <id>`.

Then `opencode` (model `coder`; agent `contoso-assistant`, the hosted agent, for the fake Jira/Confluence and HR data). Details:
[`clients/lab`](clients/lab/README.md), [`clients/opencode`](clients/opencode/README.md).

**Phone:** `https://code.lab.xmunoz.dev` → realm contoso login (password, fake users) → Open WebUI chat
on the hosted `contoso-assistant` (Jira, Confluence, HR, web search).

`lab proxy` calls `https://api.lab.xmunoz.dev` (no tunnel). Fallback over SSH: `ssh_target=<you>@<vm>`
and `gateway_url=http://localhost:8080` in `~/.config/lab/config`, then `lab tunnel up`.

**Keycloak admin:** `https://auth.lab.xmunoz.dev/admin/` (realm `master`, password + TOTP).

**Traces and metrics:** Grafana Cloud → Tempo `service.name = lab-gateway`; filter on
`agw.ai.original_model`. Audit records (one per gateway call, ~14 days): dashboard "Agent activity"
(import `platform/observability/observability/dashboards/agent-activity.json`) or Explore → Logs, filter on `sub`,
`agent`, `tool`, `decision`.

**Evals:** `python3 tenants/contoso/evals/jira-scout/run.py --show`, `tenants/contoso/evals/web-research/run.py` or
`tenants/contoso/evals/contoso-hr/run.py --identity employee|hr` (permissions), `tenants/contoso/evals/router/run.py` (who answers), `tenants/contoso/evals/attacks/run.py` (what holds under attack); add `--judge` to the first two
for the LLM verdict (`lab login` + `lab proxy` up). `tenants/contoso/evals/feedback/add.py` turns the web chat's
thumbs-down answers into cases. Details: `tenants/contoso/evals/README.md`.

## How work happens

Claude builds the lab from GitHub issues (ADR 0007):

1. `/spec <idea>` with you → issues labelled `ready` (and `human-task` for your steps).
2. `/implement <n>` or `/nightly` → PR → CI (static checks, e2e on throwaway k3s) → Automerge.
3. Flux on the VM pulls `main`; the VM posts `vm-smoke` (deployed) or opens a `fix:` issue.

You only: answer `blocked` questions, do `human-task` issues, add `human-approved` to
`needs-human` PRs (CI, Claude config, deploy, Flux wiring, roles and other authorization). `/checkin` posts a weekly summary;
`/roadmap` to change the plan.

**VM setup and ops:** [`deploy/README.md`](deploy/README.md).
