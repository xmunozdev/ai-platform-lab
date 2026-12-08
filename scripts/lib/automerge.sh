#!/usr/bin/env bash
# Which PRs Automerge (.github/workflows/automerge.yml) may merge: a head branch of this repo
# (not a fork's) named claude/<…> (Claude's work) or portal/<…> (the hub portal's forms, ADR 0029).
# Guard still holds back guarded paths until `human-approved`. Self-tested in scripts/tests/run.sh.
automerge_branch() {  # <branch> <is cross-repository: true|false>
  [[ "$2" == false && "$1" =~ ^(claude|portal)/[^/] ]]
}
