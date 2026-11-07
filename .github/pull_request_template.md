Closes #

## What changed

<!-- One or two sentences. -->

## Why / enterprise mapping

<!-- What problem this solves and which layer it maps to (docs/architecture.md §4). -->

## Acceptance criteria → smoke checks

| AC | Check |
| --- | --- |
| 1 | `platform/<name>/smoke.sh` AC1 |

## Verification

<!-- scripts/check.sh and scripts/e2e.sh output (summary lines), timings. -->

## Owner steps

<!-- "none", or what the owner must do (human-task issue, Secret to create). -->

## Checklist

- [ ] Every acceptance criterion has a smoke check (table above)
- [ ] `scripts/check.sh` and `scripts/e2e.sh` pass locally
- [ ] `reviewer` agent: no blocking findings left
- [ ] `docs/architecture.md` (components, diagrams, budget, versions) and `docs/phases.md` updated
- [ ] Guarded paths → `needs-human`
