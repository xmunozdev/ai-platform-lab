# AI Platform Lab

A miniature enterprise AI platform (hub-and-spoke "paved road") built hands-on to learn every layer:
model gateway, identity + OBO, MCP gateway, catalog, agent runtimes, observability, evals and governance.
**€0 cost, fake data only.**

- Architecture: [`docs/architecture.md`](docs/architecture.md)
- Phase plan: [`docs/phases.md`](docs/phases.md)
- Decisions: [`docs/adr/`](docs/adr/)
- What I learned: [`docs/learning-log.md`](docs/learning-log.md)
- How Claude Code works with me here: [`CLAUDE.md`](CLAUDE.md)

## Getting started (Phase 0)

1. **WSL2** (PowerShell as admin): `wsl --install` → reboot → open Ubuntu.
   Cap memory in `C:\Users\<you>\.wslconfig`:
   ```ini
   [wsl2]
   memory=4GB
   processors=2
   ```
   then `wsl --shutdown`.
2. **Put the repo in Linux** (not `/mnt/c`):
   ```bash
   mkdir -p ~/projects && cd ~/projects
   unzip /mnt/c/Users/<you>/Downloads/ai-platform-lab.zip
   cd ai-platform-lab && git init && git add . && git commit -m "chore: initial skeleton"
   ```
3. **Tools inside WSL:** git, node (via nvm), GitHub CLI (`gh`), Claude Code, OpenCode;
   kubectl and helm come in Phase 1.
4. **GitHub:** create an empty repo, push, then `gh auth login` and run
   `./scripts/create-github-issues.sh` to create milestones, labels and issues.
   Create a Projects board and add the issues.
5. **Start Claude Code** in the repo: `claude`, set the output style to **Learning** (`/config`),
   use **plan mode** (Shift+Tab), and paste the first prompt below.

## First prompt for Claude Code

> We're building an AI platform lab to learn enterprise AI platform architecture. Read CLAUDE.md,
> docs/architecture.md and docs/phases.md. We'll work phase by phase and I want to understand
> every step. Start Phase 0: first quiz me briefly on the architecture so you know what I
> understand, then propose the `.claude/settings.json` permissions. Don't create anything until I approve.

## Repo map

```
CLAUDE.md               how Claude Code works with me (teaching + safety rules)
docs/                   architecture, phases, ADRs, learning log
infra/k3s/              cluster install, namespaces, limits, network policies   (Phase 1)
platform/agentgateway/  models, failover, MCP routes, authz, token exchange     (Phases 2, 5, 6)
platform/observability/ OTel collector                                          (Phase 3)
platform/keycloak/      identity provider                                       (Phase 5)
platform/agentregistry/ catalog                                                 (Phase 7)
catalog/                agents (OpenCode .md), skills (SKILL.md), MCP entries
clients/opencode/       opencode.json template + catalog sync
data/fake-contoso/      fake Jira/Confluence data generators                    (Phase 4)
evals/                  golden sets, judge, CI gate                             (Phase 9)
scripts/                helper scripts (GitHub issues, etc.)
```
