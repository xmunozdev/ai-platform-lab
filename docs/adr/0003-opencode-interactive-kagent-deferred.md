# ADR 0003: OpenCode as the interactive runtime; kagent only for unattended agents

- **Status:** Accepted
- **Date:** 2026-11-01
- **Phase:** 2 / 8

## Context
We want coding and info agents (Jira/Confluence). An agent needs a runtime (the LLM loop).
kagent is a Kubernetes-native runtime; OpenCode runs the loop on the laptop with a human present.

## Options considered
1. kagent for everything: agents as Kubernetes resources; heavy for the VM; awkward for coding
   (needs workspace, shell, repo).
2. OpenCode for interactive agents (markdown agent files, skills, MCP); kagent later only for
   agents that must run without me.

## Decision
Option 2. kagent arrives in Phase 8 with the first unattended agent.

## Consequences
- Saves VM RAM until Phase 8.
- Two runtimes share the same building blocks (gateway, MCP tools, skills, catalog).
- Agent files on a laptop are **convenience, not control**: enforce tool access at the gateway.

## Enterprise takeaway
Interactive agents act as the user (delegated); autonomous agents need their own runtime and
identity. One catalog, two runtimes.
