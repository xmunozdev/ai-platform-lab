# Fake data: Contoso Iberia

**Phase:** 4 · **Status:** fixtures in Git (#112); loader to Atlassian pending (#113)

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

Nothing to install: plain files and Python 3 stdlib. Loading them into Atlassian is #113.

## Verify

```
python3 -m unittest discover -s data/fake-contoso -p 'test_*.py'
```

Expected: `Ran 12 tests` … `OK`. `scripts/tests/run.sh` runs the same and prints
`ok   fake-contoso fixtures (Ran 12 tests)`. The tests check the ticket schema, key sequence,
unique summaries and page titles, VPN/laptop/access/Spanish coverage, page front matter and
Markdown subset, the conflicting VPN pair, and that no email outside
`@contoso-iberia.example` appears.

## Resources

None: no pods. Files only.
