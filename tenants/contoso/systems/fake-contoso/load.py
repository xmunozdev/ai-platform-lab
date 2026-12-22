#!/usr/bin/env python3
"""Load the Contoso Iberia fixtures into an Atlassian Cloud site. Stdlib only.

  ATLASSIAN_SITE=x.atlassian.net ATLASSIAN_EMAIL=... ATLASSIAN_API_TOKEN=... \\
    python3 tenants/contoso/systems/fake-contoso/load.py [--dry-run]

Creates Confluence spaces HR, IT, FIN and their pages, then the Jira issues of project ITS in key
order (assignee, status), so Jira keys equal the fixture keys. Idempotent: it never edits or
deletes existing pages or issue text, only fixes a fixture issue's status and assignee.
Exit codes: 0 ok, 1 Atlassian state or HTTP error, 2 missing or invalid environment.
"""
import argparse
import base64
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
JIRA = HERE / "jira.json"
PAGES = HERE / "pages"
PROJECT = "ITS"
SPACES = {"HR": "Human Resources", "IT": "IT", "FIN": "Finance"}
ENV = ("ATLASSIAN_SITE", "ATLASSIAN_EMAIL", "ATLASSIAN_API_TOKEN")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
RESET = f"keys only line up on an empty project: recreate {PROJECT} empty and run again"


class LoadError(Exception):
    pass


class UsageError(Exception):
    pass


def base_url(site: str) -> str:
    """`x.atlassian.net` or a full URL; plain http only on loopback, so credentials never leave in clear."""
    site = site.strip().rstrip("/")
    if "://" not in site:
        site = "https://" + site
    u = urllib.parse.urlsplit(site)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOOPBACK):
        raise UsageError(f"ATLASSIAN_SITE must be https (got {u.scheme}://{u.hostname})")
    return f"{u.scheme}://{u.netloc}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would resend the Authorization header to wherever a redirect points: refuse instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LoadError(f"{req.get_method()} {urllib.parse.urlsplit(req.full_url).path}: "
                        f"HTTP {code} redirect refused (is ATLASSIAN_SITE right?)")


class Http:
    """JSON over HTTPS with Basic auth. Every error message is redacted; headers are never printed."""

    def __init__(self, site: str, email: str, token: str, dry_run: bool):
        self.base = base_url(site)
        cred = base64.b64encode(f"{email}:{token}".encode()).decode()
        self.auth = "Basic " + cred
        self.secrets = sorted({token, cred, urllib.parse.quote(token, safe="")}, key=len, reverse=True)
        self.dry_run = dry_run
        loopback = urllib.parse.urlsplit(self.base).hostname in LOOPBACK
        handlers = [NoRedirect()] + ([urllib.request.ProxyHandler({})] if loopback else [])
        self.opener = urllib.request.build_opener(*handlers)
        self.calls = 0

    def redact(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "***")
        return text

    def call(self, method: str, path: str, body=None, missing_ok: bool = False):
        """Return the parsed JSON body (None if empty), or None on 404 when missing_ok."""
        if self.dry_run and method != "GET":
            raise LoadError(f"dry run: refusing {method} {path}")
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": self.auth, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        for attempt in (1, 2):
            req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
            self.calls += 1
            try:
                with self.opener.open(req, timeout=30) as r:
                    raw = r.read()
                try:
                    return json.loads(raw) if raw.strip() else None
                except ValueError:
                    raise LoadError(f"{method} {path}: response is not JSON (wrong ATLASSIAN_SITE?)") from None
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")
                if e.code == 429 and attempt == 1:
                    try:
                        wait = float(e.headers.get("Retry-After") or 5)
                    except ValueError:
                        wait = 5
                    time.sleep(min(max(wait, 0), 60))
                    continue
                if e.code == 404 and missing_ok:
                    return None
                raise LoadError(f"{method} {path}: HTTP {e.code}: {self.redact(text)[:300]}") from None
            except (urllib.error.URLError, OSError) as e:
                raise LoadError(self.redact(f"{method} {path}: {getattr(e, 'reason', e)}")) from None
        raise LoadError(f"{method} {path}: HTTP 429 twice, try again later")

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body):
        return self.call("POST", path, body)

    def put(self, path, body):
        return self.call("PUT", path, body)


# --- fixtures and converters ---

def load_tickets() -> list:
    return json.loads(JIRA.read_text(encoding="utf-8"))


def load_pages() -> list:
    """[(space, slug, meta, body)] sorted by space and slug."""
    out = []
    for p in sorted(PAGES.glob("*/*.md")):
        m = re.match(r"---\n(.*?)\n---\n(.*)", p.read_text(encoding="utf-8"), re.S)
        if not m:
            raise LoadError(f"{p}: no front matter")
        meta = dict(line.split(": ", 1) for line in m.group(1).splitlines())
        out.append((meta["space"], p.stem, meta, m.group(2)))
    return out


def md_to_storage(body: str, title: str, updated: str) -> str:
    """The fixtures' Markdown subset → Confluence storage format. The `# title` heading is dropped
    (Confluence shows the title); a `Last updated` line keeps the fixture date, which REST can't set."""
    out = [f"<p><em>Last updated: {html.escape(updated)}</em></p>"]
    para, items, rows = [], [], []
    esc = html.escape

    def flush():
        if para:
            out.append(f"<p>{esc(' '.join(para))}</p>")
        if items:
            out.append("<ul>" + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ul>")
        if rows:
            head, *rest = rows
            th = "".join(f"<th>{esc(c)}</th>" for c in head)
            tds = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rest)
            out.append(f"<table><tbody><tr>{th}</tr>{tds}</tbody></table>")
        para.clear(), items.clear(), rows.clear()

    for line in body.splitlines():
        s = line.rstrip()
        h = re.match(r"(#{1,3}) (.+)", s)
        if not s:
            flush()
        elif s == f"# {title}":
            flush()
        elif h:
            flush()
            n = len(h.group(1))
            out.append(f"<h{n}>{esc(h.group(2))}</h{n}>")
        elif s.startswith("- "):
            if para or rows:
                flush()
            items.append(s[2:])
        elif s.startswith("|"):
            if para or items:
                flush()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows.append(cells)
        elif re.match(r"(```|~~~|>|<|\d+[.)] |[*+] |\s)", s):
            raise LoadError(f"unsupported Markdown in {title!r}: {s!r}")
        else:
            if items or rows:
                flush()
            para.append(s)
    flush()
    return "".join(out)


def adf(text: str) -> dict:
    """Plain text → Atlassian Document Format, one paragraph per blank-line block."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    return {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": b}]} for b in blocks]}


def key_num(key: str) -> int:
    return int(key.rsplit("-", 1)[1])


# --- Jira ---

def issue_types(http: Http) -> dict:
    out, start = {}, 0
    while True:
        r = http.get(f"/rest/api/3/issue/createmeta/{PROJECT}/issuetypes?startAt={start}&maxResults=50")
        vals = r.get("issueTypes", [])  # Cloud shape (PageOfCreateMetaIssueTypes)
        out.update({v["name"]: v["id"] for v in vals})
        start += len(vals)
        if not vals or start >= r.get("total", start):
            return out


def project_keys(http: Http) -> list:
    keys, token = [], None
    while True:
        q = {"jql": f"project = {PROJECT} ORDER BY key ASC", "fields": "summary", "maxResults": "100"}
        if token:
            q["nextPageToken"] = token
        r = http.get("/rest/api/3/search/jql?" + urllib.parse.urlencode(q))
        keys += [i["key"] for i in r.get("issues", [])]
        token = r.get("nextPageToken")
        if r.get("isLast", True) or not token:
            return keys


def get_issue(http: Http, key: str):
    return http.get(f"/rest/api/3/issue/{key}?fields=summary,status,assignee", missing_ok=True)


def drift(issue: dict, t: dict, me: str) -> list:
    """What differs between an existing fixture issue and its fixture: [(field, now, want)]."""
    f = issue["fields"]
    now_assignee = (f.get("assignee") or {}).get("accountId")
    want_assignee = me if t["mine"] else None
    out = []
    if now_assignee != want_assignee:
        out.append(("assignee", "me" if now_assignee == me else now_assignee or "nobody",
                    "me" if t["mine"] else "nobody"))
    if f["status"]["name"] != t["status"]:
        out.append(("status", f["status"]["name"], t["status"]))
    return out


def fix(http: Http, key: str, t: dict, me: str, changes: list):
    for field, _, want in changes:
        if field == "assignee":
            http.put(f"/rest/api/3/issue/{key}/assignee", {"accountId": me if t["mine"] else None})
        else:
            trs = http.get(f"/rest/api/3/issue/{key}/transitions").get("transitions", [])
            tr = next((x for x in trs if x["to"]["name"] == want), None)
            if not tr:
                raise LoadError(f"{key}: no transition to {want!r} (have {[x['to']['name'] for x in trs]})")
            http.post(f"/rest/api/3/issue/{key}/transitions", {"transition": {"id": tr["id"]}})


def plan_jira(http: Http, tickets: list, me: str) -> list:
    """GET-only checks. Returns [(ticket, None | drift list)]: None = create. Raises on foreign issues."""
    if http.get(f"/rest/api/3/project/{PROJECT}", missing_ok=True) is None:
        raise LoadError(f"Jira project {PROJECT} not found: create it first (tenants/contoso/systems/fake-contoso/README.md)")
    types = issue_types(http)
    missing = sorted({t["type"] for t in tickets} - set(types))
    if missing:
        raise LoadError(f"project {PROJECT} lacks issue types {', '.join(missing)}: add them in "
                        f"Project settings → Issue types, then run again")
    fixture_keys = {t["key"] for t in tickets}
    foreign = [k for k in project_keys(http) if k not in fixture_keys]
    if foreign:
        raise LoadError(f"project {PROJECT} holds issues that aren't fixtures: {', '.join(foreign[:10])}; {RESET}")
    plan, first_missing = [], None
    for t in tickets:
        issue = get_issue(http, t["key"])
        if issue is None:
            first_missing = first_missing or t["key"]
            plan.append((t, None))
            continue
        if issue["fields"]["summary"] != t["summary"]:
            raise LoadError(f"{t['key']} is not a fixture (summary {issue['fields']['summary']!r}); {RESET}")
        if first_missing:
            raise LoadError(f"{first_missing} is missing but {t['key']} exists; {RESET}")
        plan.append((t, drift(issue, t, me)))
    return plan


# --- Confluence ---

def plan_confluence(http: Http, pages: list) -> tuple:
    """Returns (space ids by key for existing spaces, spaces to create, pages to create)."""
    r = http.get("/wiki/api/v2/spaces?" + urllib.parse.urlencode({"keys": ",".join(SPACES), "limit": "25"}))
    ids = {s["key"]: s["id"] for s in r.get("results", [])}
    new_spaces = [k for k in SPACES if k not in ids]
    new_pages = []
    for space, slug, meta, body in pages:
        if space in ids:
            q = urllib.parse.urlencode({"title": meta["title"], "limit": "5"})
            if http.get(f"/wiki/api/v2/spaces/{ids[space]}/pages?{q}").get("results"):
                continue
        new_pages.append((space, slug, meta, body))
    return ids, new_spaces, new_pages


def space_id(http: Http, key: str) -> str:
    r = http.get("/wiki/api/v2/spaces?" + urllib.parse.urlencode({"keys": key}))
    for s in r.get("results", []):
        if s["key"] == key:
            return s["id"]
    raise LoadError(f"space {key} was created but isn't listed yet; run again")


# --- main ---

def run(http: Http, dry_run: bool) -> int:
    tickets, pages = load_tickets(), load_pages()
    me = http.get("/rest/api/3/myself")["accountId"]
    jira = plan_jira(http, tickets, me)
    ids, new_spaces, new_pages = plan_confluence(http, pages)
    creates = [t for t, d in jira if d is None]
    updates = [(t, d) for t, d in jira if d]
    if not (new_spaces or new_pages or creates or updates):
        print("unchanged")
        return 0
    verb = "would create" if dry_run else "created"
    for key in new_spaces:
        if not dry_run:
            http.post("/wiki/rest/api/space", {"key": key, "name": SPACES[key], "description": {
                "plain": {"value": f"Contoso Iberia {SPACES[key]} (fake data)", "representation": "plain"}}})
            ids[key] = space_id(http, key)
        print(f"{verb} space {key}")
    for space, slug, meta, body in new_pages:
        if not dry_run:
            http.post("/wiki/api/v2/pages", {"spaceId": ids[space], "status": "current", "title": meta["title"],
                                             "body": {"representation": "storage",
                                                      "value": md_to_storage(body, meta["title"], meta["updated"])}})
        print(f"{verb} page {space}/{slug}")
    types = issue_types(http) if creates and not dry_run else {}
    for t, changes in jira:
        if changes is None:
            if not dry_run:
                r = http.post("/rest/api/3/issue", {"fields": {
                    "project": {"key": PROJECT}, "issuetype": {"id": types[t["type"]]}, "summary": t["summary"],
                    "description": adf(t["description"]), "labels": t["labels"]}})
                if r["key"] != t["key"]:
                    raise LoadError(f"created {r['key']}, expected {t['key']}; {RESET}")
                fix(http, t["key"], t, me, drift(get_issue(http, t["key"]), t, me))
            print(f"{verb} {t['key']} ({t['type']}, {t['status']}{', mine' if t['mine'] else ''})")
        elif changes:
            if not dry_run:
                fix(http, t["key"], t, me, changes)
            what = "; ".join(f"{f} {a} → {b}" for f, a, b in changes)
            print(f"{'would update' if dry_run else 'updated'} {t['key']}: {what}")
    if dry_run:
        print(f"plan: {len(new_spaces)} spaces, {len(new_pages)} pages, {len(creates)} issues to create, "
              f"{len(updates)} issues to update")
    else:
        print(f"done: created {len(new_spaces)} spaces, {len(new_pages)} pages, {len(creates)} issues; "
              f"updated {len(updates)} issues")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="load.py", description="Load the Contoso Iberia fixtures into Atlassian.")
    p.add_argument("--dry-run", action="store_true", help="print the planned actions; only GET requests")
    args = p.parse_args(argv)
    missing = [v for v in ENV if not os.environ.get(v)]
    if missing:
        print(f"load: missing environment variable {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        http = Http(*(os.environ[v] for v in ENV), dry_run=args.dry_run)
    except UsageError as e:
        print(f"load: {e}", file=sys.stderr)
        return 2
    try:
        return run(http, args.dry_run)
    except LoadError as e:
        print(f"load: {http.redact(str(e))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
