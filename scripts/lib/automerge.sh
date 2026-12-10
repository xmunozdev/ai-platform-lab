#!/usr/bin/env bash
# Which PRs Automerge (.github/workflows/automerge.yml) may merge: a head branch of this repo
# (not a fork's) named claude/<…> (Claude's work) or portal/<…> (the hub portal's forms, ADR 0029).
# Guard still holds back guarded paths until `human-approved`. Self-tested in scripts/tests/run.sh.
automerge_branch() {  # <branch> <is cross-repository: true|false>
  [[ "$2" == false && "$1" =~ ^(claude|portal)/[^/] ]]
}

# Changed paths (stdin, one per line) that can change an agent's answers: such a PR runs the
# golden sets (CI job `evals`) and Automerge requires that check too.
eval_gated() {
  grep -qE '^(catalog|platform/agentgateway|platform/rovo-mcp|evals)/'
}
