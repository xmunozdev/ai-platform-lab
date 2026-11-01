#!/usr/bin/env bash
# Creates labels, milestones (one per phase) and issues (one per task) in the current GitHub repo.
# Requirements: GitHub CLI (`gh`) authenticated (`gh auth login`), run from inside the repo.
# Safe to re-run: existing labels/milestones are skipped; issues are skipped if the title exists.
set -euo pipefail

REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
echo "Repo: $REPO"

# --- Labels -------------------------------------------------------------------
label() { gh label create "$1" --color "$2" --description "$3" --repo "$REPO" 2>/dev/null \
  && echo "label: $1" || echo "label exists: $1"; }
label "infra"         "5319e7" "Cluster, network, VM"
label "gateway"       "0e8a16" "agentgateway: models, MCP, authz"
label "identity"      "d93f0b" "Keycloak, tokens, OBO"
label "observability" "1d76db" "OTel, traces, metrics"
label "catalog"       "fbca04" "agentregistry, skills, agents"
label "agents"        "c5def5" "OpenCode / kagent agents"
label "evals"         "b60205" "Golden sets, judge, CI"
label "docs"          "cccccc" "Architecture, ADRs, learning log"

# --- Milestones ---------------------------------------------------------------
milestone() {
  if gh api "repos/$REPO/milestones?state=all&per_page=100" -q '.[].title' | grep -Fxq "$1"; then
    echo "milestone exists: $1"
  else
    gh api "repos/$REPO/milestones" -f title="$1" -f description="$2" >/dev/null && echo "milestone: $1"
  fi
}
M0="Phase 0 — Foundations";        milestone "$M0" "Dev environment, repo, board, shared understanding"
M1="Phase 1 — Cluster";            milestone "$M1" "k3s on the VM, namespaces, limits, tunnel, network policies"
M2="Phase 2 — Model gateway";      milestone "$M2" "agentgateway, free providers, failover, OpenCode"
M3="Phase 3 — Observability";      milestone "$M3" "OTel collector to Grafana Cloud"
M4="Phase 4 — Tools and knowledge"; milestone "$M4" "Fake Contoso data, Atlassian MCP, jira-scout"
M5="Phase 5 — Identity";           milestone "$M5" "Keycloak, users/roles, JWT validation"
M6="Phase 6 — MCP gateway";        milestone "$M6" "contoso-hr MCP, CEL authz, token exchange, data rules"
M7="Phase 7 — Catalog";            milestone "$M7" "agentregistry, skills, sync to OpenCode"
M8="Phase 8 — Autonomous agent";   milestone "$M8" "kagent, nightly digest, own identity"
M9="Phase 9 — Evals and governance"; milestone "$M9" "Golden sets, judge, CI gate, inventory"

# --- Issues -------------------------------------------------------------------
EXISTING="$(gh issue list --repo "$REPO" --state all --limit 500 --json title -q '.[].title')"
issue() { # milestone label title body
  if grep -Fxq "$3" <<<"$EXISTING"; then echo "issue exists: $3"; return; fi
  gh issue create --repo "$REPO" --milestone "$1" --label "$2" --title "$3" \
    --body "$4

**Definition of done:** plan approved · built together · I ran the verification · ADR/learning-log updated · PR merged.
See docs/phases.md." >/dev/null && echo "issue: $3"
}

issue "$M0" docs  "Set up WSL2 and tools" "Install WSL2 (Ubuntu), cap memory in .wslconfig, install git, node, gh, claude, opencode inside WSL. Repo in ~/projects."
issue "$M0" docs  "Create repo, board and issues" "Push skeleton, run scripts/create-github-issues.sh, create a GitHub Projects board."
issue "$M0" docs  "Configure Claude Code permissions" "Review CLAUDE.md; create .claude/settings.json together: deny reading .env, ask before kubectl/helm."
issue "$M0" docs  "Explain the architecture in my own words" "Write it in docs/learning-log.md (Phase 0 entry)."

issue "$M1" infra "Install k3s on the VM" "Pinned version; disable unneeded components; record version in architecture.md."
issue "$M1" infra "Namespaces, LimitRanges and quotas" "platform, identity, tools, agents, observability; defaults for requests/limits."
issue "$M1" infra "SSH tunnel and kubeconfig from WSL" "No public ports. kubectl works from the laptop."
issue "$M1" infra "Baseline NetworkPolicies" "Default deny; allow only required traffic. Test a pod can't reach the internet."

issue "$M2" gateway "Free model provider accounts and secrets" "2–3 free providers, no payment methods; keys as Kubernetes Secrets."
issue "$M2" gateway "Install agentgateway with model aliases" "Aliases coder, fast, judge. Pinned version."
issue "$M2" gateway "Failover with priority groups and health policy" "Evict on 5xx and 429; verify failover by forcing a 429."
issue "$M2" agents  "Connect OpenCode to the gateway" "clients/opencode/opencode.json via the SSH tunnel."

issue "$M3" observability "Deploy OTel collector" "Export to Grafana Cloud free."
issue "$M3" observability "Gateway traces and metrics" "agentgateway → collector; see one OpenCode request end to end."
issue "$M3" docs "ADR: content capture policy" "Metadata only by default; when (if ever) to capture prompts."

issue "$M4" agents "Atlassian Free site and fake Contoso data" "Generate fake Jira/Confluence data (data/fake-contoso), mixed ES/EN."
issue "$M4" agents "Connect OpenCode to Atlassian Rovo MCP" "OAuth; verify the Free plan supports it."
issue "$M4" agents "jira-scout agent" "Read-only, citations, step limit (catalog/agents/jira-scout.md)."
issue "$M4" evals  "Mini golden set for jira-scout" "10 questions with expected sources."

issue "$M5" identity "Deploy Keycloak" "≥ 26.2; realm contoso; users Ana/Luis/Marta; roles hr/finance/employee."
issue "$M5" identity "Clients get Keycloak tokens" "OpenCode and test clients obtain JWTs."
issue "$M5" gateway  "JWT validation at agentgateway" "No token → 401; valid → 200; expired → 401."

issue "$M6" gateway "Build contoso-hr MCP server" "Tools: get_my_absences, get_team_absences, get_salary_bands. Data filtered by token subject."
issue "$M6" gateway "Federate MCP servers behind agentgateway" "One MCP endpoint for OpenCode."
issue "$M6" gateway "CEL tool authorization by role" "Tool visibility + per-call checks."
issue "$M6" identity "Token exchange to contoso-hr" "RFC 8693 via Keycloak; downstream token minted for the server."
issue "$M6" identity "Revocation test" "Remove Ana's role → blocked after token refresh. Measure the lag."

issue "$M7" catalog "Install agentregistry" "Pinned; shared Postgres."
issue "$M7" catalog "Publish MCP servers and skills with metadata" "Owner, tier, data classification."
issue "$M7" catalog "Catalog → OpenCode sync script" "clients/opencode/sync.sh."

issue "$M8" agents "Install kagent (minimal)" "Pinned version; resource limits."
issue "$M8" agents "Nightly Jira digest agent" "Own Keycloak client identity, least privilege, step/budget limits."

issue "$M9" evals "Golden sets incl. permission and injection cases" "For jira-scout and contoso-hr."
issue "$M9" evals "Calibrated LLM judge" "judge alias; agreement with my labels ≥ 85%."
issue "$M9" evals "Eval gate in GitHub Actions" "Runs on PRs touching prompts/agents/gateway config."
issue "$M9" catalog "Inventory review" "Every agent/MCP has owner, tier, data class (AI Act-style)."
issue "$M9" identity "Optional: Entra ID Free as second IdP" "Entra OBO via agentgateway."

echo "Done. Create a Projects board and add these issues: gh project create --owner <you> --title 'AI Platform Lab'"
