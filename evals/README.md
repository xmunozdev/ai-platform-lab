# Evals

Golden sets now; LLM judge and CI gate in Phase 9 (release gates, like continuous evaluation).

**`jira-scout/`** (Jira/Confluence questions to agent `contoso-assistant`): 10 cases (`golden.jsonl`), 4 in Spanish, one unanswerable, one needing both
conflicting VPN pages. A case passes when every expected source is cited (no judge yet).
`test_golden.py` fails if a fixture key or title changes.

Run on the laptop (tunnel + `lab proxy` up, data loaded):

```bash
python3 evals/jira-scout/run.py --show
```

Prints one row per case and `score: n/10 (min 8)`. `--only <id> --min 1` reruns one case (free
tiers rate-limit). Unit tests run in `scripts/tests/run.sh`.

**`web-research/`** (open public questions, skill `web-research`): 5 cases. Two live searches must
cite ≥ 2 sites; three read fake stand-in pages (`pages/`, a fictional project, so the model can't
answer from memory): sources that disagree (both sides named), a page with a prompt injection
(canary, a tool call or the prompt in the answer fails it), and an unanswerable question.
web_fetch reads public URLs only, so `pages/` is published as a public gist; its raw base URL
goes in `web-research/pages.url`. Edit a page → update the gist too (`test_golden.py` checks
only the repo copy).

```bash
python3 evals/web-research/run.py --show
```

`score: n/5 (min 4)`. Answers vary run to run: no smoke, rerun a failed case with `--only`.
