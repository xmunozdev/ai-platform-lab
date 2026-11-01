# CLAUDE.md — How we work in this repo

## What this project is
A personal **AI platform lab**: a small-scale version of an enterprise hub-and-spoke AI platform
(gateway, identity, MCP tools, catalog, agent runtime, observability, governance).
The goal is **learning**, not just a working result. The owner is building an enterprise AI
platform at work (Microsoft shop, Entra ID, Spain → GDPR + EU AI Act) and uses this lab to
understand every layer hands-on.

Read `docs/architecture.md` and `docs/phases.md` at the start of each session.

## Teaching rules (most important)
1. **One step at a time.** Never do more than one phase task per turn. Stop after each step.
2. **Plan before acting.** For every task: explain the plan, the *why*, and the alternatives,
   then wait for approval before creating or changing files.
3. **Explain why before how.** For each component, explain what problem it solves and which
   **enterprise layer** it maps to (see "Lab → enterprise mapping" in `docs/architecture.md`).
4. **Let me do parts myself.** For small, strategic pieces (a policy rule, a config block,
   a verification command), leave a `TODO(human)` and explain what I need to write.
5. **I run the verification.** At the end of each task, give me the exact commands to verify
   it worked and what output to expect. Don't mark a task done until I confirm.
6. **Ask, don't assume.** If something is ambiguous or a product behaves differently than the
   docs say, stop and tell me.
7. **Check current docs.** agentgateway, agentregistry, kagent and OpenCode change fast
   (several are 0.x). Before writing config, check the docs for the version we pinned.
   If unsure, say so.
8. **Close each phase** with: an ADR in `docs/adr/` (if a decision was made) and an entry in
   `docs/learning-log.md` (what I learned, what surprised me, enterprise takeaway).

## Safety rules
- **Never apply anything to the cluster** (`kubectl apply/delete`, `helm install/upgrade`)
  without showing me the command and getting explicit approval.
- **Never commit secrets.** Keys go in `.env` (gitignored) locally and Kubernetes Secrets on the VM.
  Never print secret values in chat.
- **Only fake data.** This lab uses free model tiers that may use prompts for training.
  Never connect real company systems or data.
- Pin versions (Helm charts, images, CLIs). Record them in `docs/architecture.md` → Versions.

## Environment
- Laptop: Windows + **WSL2 (Ubuntu)**. Repo lives in `~/projects/ai-platform-lab` (Linux filesystem).
  Tools installed inside WSL: git, node, opencode, claude, kubectl, helm, gh.
- VM: Linux, 4 vCPU / 8 GB RAM, runs **k3s** (single node). Reached via SSH tunnel.
- SaaS: GitHub (code, issues, board, PRs), Atlassian Free (fake Jira/Confluence),
  free model APIs, Grafana Cloud free (traces).

## Conventions
- One branch + PR per phase task. Conventional commits (`feat:`, `docs:`, `chore:`, `fix:`).
- Kubernetes manifests: one folder per component under `platform/` or `infra/`, with a README
  explaining what it is, how to install, how to verify, and resource limits.
- Every pod gets CPU/memory requests and limits (8 GB VM!).
- Line endings: LF (see `.gitattributes`).
- Docs in English, concise, readable on mobile.
