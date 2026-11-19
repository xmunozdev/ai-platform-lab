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
