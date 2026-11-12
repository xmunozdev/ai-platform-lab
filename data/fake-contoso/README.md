# Fake data: Contoso Iberia

**Phase:** 4 · **Status:** fixtures in Git (#112); loader `load.py` (#113); loaded by the owner (#117)

Fake Jira tickets and Confluence pages for the fictional company *Contoso Iberia*, kept as
files so they can be reviewed and reproduced, and so the golden sets can cite fixed keys and
titles. Mixed Spanish/English.

**Rule:** everything here is fictional. No real names, companies or data. Emails only under
`@contoso-iberia.example` (checked by the tests).

## Layout

| Path | What |
| --- | --- |
| `jira.json` | 28 tickets of project `ITS`, keys `ITS-1…ITS-28` in order |
| `pages/<space>/<slug>.md` | 11 Confluence pages in spaces `HR`, `IT`, `FIN`, front matter `title`, `space`, `updated` |
| `test_fixtures.py` | stdlib `unittest` checks, run by `scripts/tests/run.sh` |
| `load.py` | loader to the Atlassian site (stdlib only) |
| `test_load.py` | loader tests against a local stub Atlassian, no network |

Ticket fields: `key`, `summary`, `description`, `type`, `status` (`To Do` / `In Progress` /
`Done`), `labels`, `mine` (assigned to the token user, the owner), `created` (ISO date).
VPN tickets carry the label `vpn`.

Pages use only headings, paragraphs, `- ` bullets and simple tables, so the loader's Markdown
→ Confluence converter stays small. `IT/vpn-access-2023` (old GlobalProtect setup, no split
tunnelling) deliberately conflicts with `IT/vpn-runbook` (current, split tunnelling for Teams),
to exercise rule 2 of `catalog/skills/cite-sources` (prefer the newest page, mention the
conflict).

Changing a key or title breaks golden-set citations: add new tickets at the end, don't renumber.

## Install

Nothing to install: plain files and Python 3 stdlib. Loading them into Atlassian: see Load.

## Load

The owner runs this once with an unscoped API token that expires after 1 day (#117). The
platform only ever holds the read-only token (ADR 0019).

```bash
ATLASSIAN_SITE=x.atlassian.net ATLASSIAN_EMAIL=... ATLASSIAN_API_TOKEN=... python3 data/fake-contoso/load.py --dry-run
```

- `--dry-run` prints `would create …` lines and a `plan:` count, and sends only GET requests.
- Without it, the loader first creates Confluence spaces `HR`, `IT`, `FIN` (v1 space API) and
  their pages (v2, storage format). Then it creates the Jira issues of `ITS` in key order, assigns
  `mine: true` tickets to the token user, and moves each issue to its fixture status.
- Idempotent: an existing page (same space and title) is never edited. An existing fixture issue
  (same key and summary) only gets its status and assignee fixed, so an interrupted run resumes.
  If nothing is left to do, it prints `unchanged`.
- All checks run before any write. It exits 1 when: project `ITS` is missing; an issue type the
  fixtures use is missing; `ITS` holds issues that aren't fixtures; a key is skipped; or a created
  key differs from its fixture key. Keys only line up on an empty project: recreate `ITS` empty
  and run again.
- Exit codes: 0 ok, 1 Atlassian state or HTTP error, 2 missing or invalid environment. The token
  is never printed; HTTP errors are redacted.

**Prerequisite:** #111 creates `ITS` as a team-managed project, which only has `Task`, `Epic` and
`Subtask`. Add the issue types `Incident`, `Service Request` and `Access Request` in Project
settings → Issue types before the first run. The loader names any that are missing.
Check that each new type has the Description and Labels fields: the loader sets both.

**Limits:** REST can't set a ticket's `created` date or a page's last-modified date, so on the
site both are the load date. Each page starts with `Last updated: <fixture date>`, so the
VPN page conflict still shows which page is newer. Golden sets must not rely on ticket dates.

## Verify

```
python3 -m unittest discover -s data/fake-contoso -p 'test_*.py'
```

Expected: `Ran 30 tests` … `OK`. `scripts/tests/run.sh` runs the same and prints
`ok   fake-contoso fixtures (Ran 30 tests)`. The tests check the ticket schema, key sequence,
unique summaries and page titles, VPN/laptop/access/Spanish coverage, page front matter and
Markdown subset, the conflicting VPN pair, and that no email outside
`@contoso-iberia.example` appears. `test_load.py` runs `load.py` against a stub Atlassian
(AC1–5 of #113: env and token redaction, GET-only dry run, creation, mismatch guards, `unchanged`).

## Resources

None: no pods. Files only.
