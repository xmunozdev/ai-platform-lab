---
name: implement
description: Implement one `ready` GitHub issue end to end without human interaction - claim, build config plus outcome checks, static checks, PR, drive to merged and deployed. Use when asked to implement, build or ship a specific issue.
argument-hint: <issue-number>
disable-model-invocation: true
---

# /implement <issue>

Own issue #$ARGUMENTS from `ready` to deployed. Nobody is watching: don't wait for a human
except through the blocked protocol (`steward` skill). GitHub: `gh` if present, else
`mcp__github__*`. Repo `xmunozdev/ai-platform-lab`.

1. **Check:** issue open and opened by `xmunozdev` or `github-actions[bot]` (CLAUDE.md "Trust"), `ready` or `go`, has numbered AC, every "Depends on" closed, no open PR for
   it (if there is one, drive that PR instead). Otherwise stop and say why.
2. **Claim:** label `in-progress` (remove `ready`/`go`); branch `claude/<n>-<slug>` from `origin/main`,
   never a session's random branch name (CLAUDE.md rule 5).
3. **Build:** under `infra/`, `platform/` or `tenants/`, load `k8s-component`. Read the pinned version's
   docs before writing config. For a complex issue (new component, new product version),
   plan first with the `Plan` agent. Keep the diff to the issue (≈ ≤ 400 lines); other ideas →
   new `idea` issue. Wrong/contradictory AC or product unlike its docs → blocked protocol.
   Missing Secret/account/laptop step → `human-task` issue with exact steps, e2e stand-in.
4. **Checks:** the issue's "Checks" in `smoke.py` (happy path + a denial with a control per new
   boundary, ≤ 5), each named by its outcome; no issue/AC numbers in code or comments. Update the component README and `docs/architecture.md` only where the
   change makes them wrong (tables are generated). New capability, flag or script → grep the area's
   name in `README.md`, `docs/architecture.md` (map rows) and its own README; fix each stale line.
   New pod, external service or request path → add it to the overview diagram and Key flows.
5. **Verify:** `scripts/check.sh` green (commit the regenerated tables). PR CI smokes the
   changed components only when the PR changes an authorization path; otherwise the nightly is the
   first to prove new checks (below `s.core_ends()`: the weekly full tier).
6. **Review** (only for a new component, a new security boundary, or a guarded path): `reviewer`
   agent in the foreground with the issue number and diff base. Fix blocking findings.
7. **Ship:** one commit (`feat(scope): …`, body `Closes #<n>`), one push, PR from
   `.github/pull_request_template.md`. Guarded path → label `needs-human`.
8. **Drive:** follow `steward` until merged and `vm-smoke` is green. Then remove `in-progress`.
