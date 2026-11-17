Closes #

## What changed

<!-- One or two sentences. -->

## Why / enterprise mapping

<!-- What problem this solves and which layer it maps to (docs/architecture.md §4). -->

## Checks

<!-- The outcome checks added (max 5): happy path, plus a denial with a control per new
security boundary. Nothing that restates Git, tests an upstream product or greps docs. -->

-

## Verification

<!-- scripts/check.sh and scripts/e2e.sh output (summary lines), timings. -->

## Owner steps

<!-- "none", or what the owner must do (human-task issue, Secret to create). -->

## Checklist

- [ ] Outcome and boundary checks added (max 5), nothing that restates Git
- [ ] `scripts/check.sh` and `scripts/e2e.sh` pass locally
- [ ] `reviewer` agent: no blocking findings left
- [ ] `docs/architecture.md` (components, diagrams, budget, versions) and `docs/phases.md` updated
- [ ] Guarded paths → `needs-human`
