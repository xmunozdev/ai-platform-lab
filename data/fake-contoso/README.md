# Fake data: Contoso Iberia

Fictional Jira tickets and Confluence pages (Spanish/English) for the info agent and golden
sets. No real data; emails only `@contoso-iberia.example` (tested).

- `jira.json`: 28 tickets, project `ITS`, keys `ITS-1…28` in order. Add at the end, never
  renumber (golden sets cite keys and titles).
- `pages/<space>/<slug>.md`: 11 pages in `HR`, `IT`, `FIN`. `IT/vpn-access-2023` deliberately
  conflicts with `IT/vpn-runbook`.
- `hr/`: employees (Ana, Luis, Marta + non-login staff; Marta reports to Luis), absences and
  salary bands, keyed by Keycloak `preferred_username`. Baked into the `contoso-hr` image.
- `load.py`: loads them into Atlassian (stdlib). Idempotent, all checks before writes, never
  prints the token. Needs an empty `ITS` project with issue types `Incident`,
  `Service Request`, `Access Request` added.

```bash
ATLASSIAN_SITE=x.atlassian.net ATLASSIAN_EMAIL=... ATLASSIAN_API_TOKEN=... python3 data/fake-contoso/load.py --dry-run
```

Use a write token that expires in 1 day; the platform only holds the read-only one. REST can't
set dates, so pages start with `Last updated: <date>`. Tests: `scripts/tests/run.sh`.
