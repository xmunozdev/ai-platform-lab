# Evals

**Phase:** 4 (baseline), 9 · **Status:** `jira-scout/` golden set + laptop runner (#19); judge and CI gate in Phase 9

Golden sets (`*.jsonl`), calibrated LLM judge rubrics, and a GitHub Action that runs them on PRs touching prompts, agents or gateway config. Include permission and prompt-injection cases, not just answer quality.

**Enterprise mapping:** release gates + continuous evaluation (Lesson 4). L4 in `docs/architecture.md` §4.

## jira-scout baseline (Phase 4)

| Path | What |
| --- | --- |
| `jira-scout/golden.jsonl` | 10 cases `{id, question, lang, expect_sources, expect_unknown}` |
| `jira-scout/run.py` | runs each case through `opencode run --agent jira-scout`, scores, exits 1 below `--min` |
| `jira-scout/test_golden.py` | every `expect_sources` entry is a `jira.json` key or page title in `data/fake-contoso/` (#112), plus coverage |
| `jira-scout/test_run.py` | runs `run.py` with a stub `opencode` on `PATH` |

The cases: both Phase 4 Verify questions ("my open VPN tickets" → ITS-1, ITS-2, ITS-6; "how do
I request a laptop?"), 4 in Spanish, one with no answer in the data (parking), and split
tunnelling for Teams, which must cite both conflicting VPN pages (`cite-sources` rule 2).

**Scoring** (no LLM judge yet): a case passes when every expected source appears in the answer.
Jira keys match on word boundaries (`ITS-1` is not `ITS-10`); page titles match ignoring case,
spacing and dash style. An `expect_unknown` case passes when the answer says "I don't know" or
"No lo sé". Extra citations are not penalised, and wrong facts with the right citation still pass:
that is the judge's job in Phase 9 (#33–#35).

Changing a fixture key or title breaks the golden set: `test_golden.py` fails.

## Install

Nothing to install: Python 3 stdlib. The run needs the laptop harness (`lab setup`, `lab
tunnel`; `clients/lab/README.md`), OpenCode at the pinned version, and the fake data loaded (#117).

## Verify

Unit tests (no model, no network; also run by `scripts/tests/run.sh`):

```
python3 -m unittest discover -s evals/jira-scout -p 'test_*.py'
```

Expected: `Ran 10 tests` … `OK`.

Real run on the laptop (Phase 4 verify, #118), tunnel up:

```
python3 evals/jira-scout/run.py --show
```

Expected: one row per case (`case  lang  result  tools  detail`), then `score: n/10 (min 8)`;
exit 0 when n ≥ 8. Each case is one `opencode run --agent jira-scout --format json`, started
in a temp directory so the repo's `CLAUDE.md` doesn't reach the agent. `tools` counts tool calls.
Options: `--only <id> … --min 1` for single cases, `--timeout` (default 300 s per case),
`--opencode <path>`. Free tiers rate-limit: a 429 shows as `error: …` on that row; rerun it with
`--only`.

## Resources

None: no pods. Runs on the laptop.
