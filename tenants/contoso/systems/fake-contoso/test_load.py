"""Tests for tenants/contoso/systems/fake-contoso/load.py. Stdlib only; no network.

Each test runs load.py as a subprocess against a local stub HTTP server that keeps a tiny
in-memory Jira + Confluence and logs every request.
Run: python3 -m unittest discover -s tenants/contoso/systems/fake-contoso -p 'test_*.py'
"""
import ast
import base64
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOAD = HERE / "load.py"
TICKETS = json.loads((HERE / "jira.json").read_text(encoding="utf-8"))
N_PAGES = len(list((HERE / "pages").glob("*/*.md")))
EMAIL = "owner@contoso-iberia.example"
TOKEN = "not-a-real-token"  # low entropy on purpose: a fake, not a secret
CRED = base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
ME = "acc-me"
TYPES = ["Task", "Incident", "Service Request", "Access Request", "Epic"]
STATUSES = ["To Do", "In Progress", "Done"]


def import_load():
    spec = importlib.util.spec_from_file_location("contoso_load", LOAD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class State:
    def __init__(self, project=True, types=TYPES, counter=1):
        self.project = project
        self.types = {name: str(i) for i, name in enumerate(types, 10)}
        self.counter = counter
        self.issues = {}  # key -> {summary, type, labels, description, status, assignee}
        self.spaces = {}  # key -> id
        self.pages = []  # {spaceId, title, body}
        self.log = []  # (method, path, body)
        self.fail = None  # (code, body) for every request
        self.throttle = 0  # number of 429s to send first

    def seed(self, n, **override):
        """Pretend ITS-1..n were loaded from the fixtures; override fields per key."""
        for t in TICKETS[:n]:
            self.issues[t["key"]] = {"summary": t["summary"], "type": t["type"], "labels": t["labels"],
                                     "description": None, "status": t["status"],
                                     "assignee": ME if t["mine"] else None, **override.get(t["key"], {})}
        self.counter = n + 1


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        if code == 429:
            self.send_header("Retry-After", "0")
        if 300 <= code < 400:
            self.send_header("Location", "http://127.0.0.1:9/elsewhere")
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_any(self, method):
        st: State = self.server.state
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        st.log.append((method, self.path, body))
        if st.fail:
            code, text = st.fail
            # A careless API echoing credentials back: the loader must still not print them.
            return self.reply(code, {"message": text, "auth": self.headers.get("Authorization")})
        if st.throttle:
            st.throttle -= 1
            return self.reply(429, {"message": "slow down"})
        if self.headers.get("Authorization") != f"Basic {CRED}":
            return self.reply(401, {"message": "bad auth"})
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        p = u.path
        if (method, p) == ("GET", "/rest/api/3/myself"):
            return self.reply(200, {"accountId": ME})
        if (method, p) == ("GET", "/rest/api/3/project/ITS"):
            return self.reply(200 if st.project else 404, {"key": "ITS"})
        if (method, p) == ("GET", "/rest/api/3/issue/createmeta/ITS/issuetypes"):
            vals = [{"id": i, "name": nm} for nm, i in st.types.items()]
            start, size = int(q.get("startAt", 0)), 2  # tiny pages to exercise paging
            return self.reply(200, {"issueTypes": vals[start:start + size], "startAt": start, "maxResults": size,
                                    "total": len(vals)})
        if (method, p) == ("GET", "/rest/api/3/search/jql"):
            keys = sorted(st.issues, key=lambda k: int(k.split("-")[1]))
            start, size = int(q.get("nextPageToken", 0)), 10  # small pages to exercise paging
            page = {"issues": [{"key": k} for k in keys[start:start + size]], "isLast": start + size >= len(keys)}
            if not page["isLast"]:
                page["nextPageToken"] = str(start + size)
            return self.reply(200, page)
        if (method, p) == ("POST", "/rest/api/3/issue"):
            f = body["fields"]
            key = f"ITS-{st.counter}"
            st.counter += 1
            name = next(nm for nm, i in st.types.items() if i == f["issuetype"]["id"])
            st.issues[key] = {"summary": f["summary"], "type": name, "labels": f["labels"],
                              "description": f["description"], "status": "To Do", "assignee": None}
            return self.reply(201, {"id": "1", "key": key})
        parts = p.split("/")
        if p.startswith("/rest/api/3/issue/ITS-"):
            key = parts[5]
            issue = st.issues.get(key)
            if issue is None:
                return self.reply(404, {"errorMessages": ["Issue does not exist"]})
            if method == "GET" and len(parts) == 6:
                a = {"accountId": issue["assignee"]} if issue["assignee"] else None
                return self.reply(200, {"key": key, "fields": {"summary": issue["summary"],
                                                               "status": {"name": issue["status"]}, "assignee": a}})
            if (method, parts[6]) == ("PUT", "assignee"):
                issue["assignee"] = body["accountId"]
                return self.reply(204)
            if (method, parts[6]) == ("GET", "transitions"):
                return self.reply(200, {"transitions": [{"id": str(i), "name": s, "to": {"name": s}}
                                                        for i, s in enumerate(STATUSES, 21)]})
            if (method, parts[6]) == ("POST", "transitions"):
                issue["status"] = STATUSES[int(body["transition"]["id"]) - 21]
                return self.reply(204)
        if (method, p) == ("GET", "/wiki/api/v2/spaces"):
            keys = q["keys"].split(",")
            return self.reply(200, {"results": [{"key": k, "id": st.spaces[k]} for k in keys if k in st.spaces]})
        if (method, p) == ("POST", "/wiki/rest/api/space"):
            st.spaces[body["key"]] = str(100 + len(st.spaces))
            return self.reply(200, {"key": body["key"], "id": int(st.spaces[body["key"]])})
        if method == "GET" and p.startswith("/wiki/api/v2/spaces/") and p.endswith("/pages"):
            return self.reply(200, {"results": [{"id": "1", "title": pg["title"]} for pg in st.pages
                                                if pg["spaceId"] == parts[5] and pg["title"] == q["title"]]})
        if (method, p) == ("POST", "/wiki/api/v2/pages"):
            st.pages.append({"spaceId": body["spaceId"], "title": body["title"], "body": body["body"]["value"]})
            return self.reply(200, {"id": str(len(st.pages))})
        return self.reply(404, {"message": f"stub: no route {method} {p}"})

    def do_GET(self):  # noqa: N802 (stdlib name)
        self.handle_any("GET")

    def do_POST(self):  # noqa: N802
        self.handle_any("POST")

    def do_PUT(self):  # noqa: N802
        self.handle_any("PUT")


class Base(unittest.TestCase):
    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.srv.state = self.st = State()
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def run_load(self, *args, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("ATLASSIAN_")}
        e.update({"ATLASSIAN_SITE": f"http://127.0.0.1:{self.srv.server_address[1]}",
                  "ATLASSIAN_EMAIL": EMAIL, "ATLASSIAN_API_TOKEN": TOKEN})
        e.update(env or {})
        e = {k: v for k, v in e.items() if v is not None}
        r = subprocess.run([sys.executable, str(LOAD), *args], capture_output=True, text=True, env=e, timeout=60)
        out = r.stdout + r.stderr
        for secret in (TOKEN, CRED):
            self.assertNotIn(secret, out, "secret printed")
        return r.returncode, out

    def writes(self):
        return [(m, p) for m, p, _ in self.st.log if m != "GET"]


class Env(Base):
    def test_each_missing_variable_exits_2_naming_it(self):
        for var in ("ATLASSIAN_SITE", "ATLASSIAN_EMAIL", "ATLASSIAN_API_TOKEN"):
            with self.subTest(var):
                rc, out = self.run_load(env={var: None})
                self.assertEqual(rc, 2, out)
                self.assertIn(var, out)
        self.assertEqual(self.st.log, [], "no request without credentials")

    def test_http_error_never_prints_the_token(self):
        self.st.fail = (401, f"invalid token {TOKEN} for {EMAIL}")
        rc, out = self.run_load()  # run_load asserts token and base64 credential are absent
        self.assertEqual(rc, 1, out)
        self.assertIn("HTTP 401", out)
        self.assertIn("***", out)
        self.assertNotIn("Traceback", out)

    def test_plain_http_refused_off_loopback(self):
        rc, out = self.run_load(env={"ATLASSIAN_SITE": "http://contoso.atlassian.net"})
        self.assertEqual(rc, 2, out)
        self.assertIn("https", out)


class DryRun(Base):
    def test_dry_run_plans_everything_with_get_only(self):
        rc, out = self.run_load("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.writes(), [])
        self.assertTrue(self.st.log)
        self.assertEqual(out.count("would create space "), 3)
        self.assertEqual(out.count("would create page "), N_PAGES)
        self.assertEqual(sum(l.startswith("would create ITS-") for l in out.splitlines()), len(TICKETS))
        self.assertIn(f"plan: 3 spaces, {N_PAGES} pages, {len(TICKETS)} issues to create, 0 issues to update", out)
        self.assertEqual((self.st.issues, self.st.spaces, self.st.pages), ({}, {}, []))

    def test_dry_run_shows_updates(self):
        self.st.seed(3, **{"ITS-3": {"status": "To Do"}})
        rc, out = self.run_load("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("would update ITS-3: status To Do → Done", out)
        self.assertEqual(self.writes(), [])


class Create(Base):
    def test_full_load(self):
        rc, out = self.run_load()
        self.assertEqual(rc, 0, out)
        self.assertEqual(set(self.st.spaces), {"HR", "IT", "FIN"})
        self.assertEqual(len(self.st.pages), N_PAGES)
        runbook = next(pg["body"] for pg in self.st.pages if pg["title"] == "VPN access – IT Runbook")
        self.assertEqual(self.st.spaces["IT"], next(pg["spaceId"] for pg in self.st.pages
                                                    if pg["title"] == "VPN access – IT Runbook"))
        for tag in ("<h2>Connect</h2>", "<ul><li>", "<table><tbody><tr><th>Symptom</th>",
                    "<p><em>Last updated: 2026-07-01</em></p>"):
            self.assertIn(tag, runbook)
        self.assertNotIn("<h1>VPN access", runbook, "title heading is dropped")
        # Issues: created in key order, with type, labels, ADF description, assignee and status.
        created = [b["fields"]["summary"] for m, p, b in self.st.log if (m, p) == ("POST", "/rest/api/3/issue")]
        self.assertEqual(created, [t["summary"] for t in TICKETS])
        self.assertEqual(list(self.st.issues), [t["key"] for t in TICKETS])
        for t in TICKETS:
            i = self.st.issues[t["key"]]
            self.assertEqual((i["summary"], i["type"], i["labels"], i["status"], i["assignee"]),
                             (t["summary"], t["type"], t["labels"], t["status"], ME if t["mine"] else None), t["key"])
            self.assertEqual(i["description"]["content"][0]["content"][0]["text"], t["description"].strip())
        self.assertIn(f"done: created 3 spaces, {N_PAGES} pages, {len(TICKETS)} issues; updated 0 issues", out)

    def test_existing_space_and_page_are_kept(self):
        self.st.spaces["IT"] = "77"
        self.st.pages.append({"spaceId": "77", "title": "VPN access – IT Runbook", "body": "owner edit"})
        rc, out = self.run_load()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("space IT", out)
        self.assertNotIn("page IT/vpn-runbook", out)
        self.assertEqual([pg["body"] for pg in self.st.pages if pg["title"] == "VPN access – IT Runbook"], ["owner edit"])

    def test_converter(self):
        load = import_load()
        body = "# T\n\nIntro line one\nline two & <b>.\n\n## Steps\n\n- a\n- b\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n"
        self.assertEqual(load.md_to_storage(body, "T", "2026-01-02"),
                         "<p><em>Last updated: 2026-01-02</em></p><p>Intro line one line two &amp; &lt;b&gt;.</p>"
                         "<h2>Steps</h2><ul><li>a</li><li>b</li></ul>"
                         "<table><tbody><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></tbody></table>")
        with self.assertRaises(load.LoadError):
            load.md_to_storage("```\ncode\n```\n", "T", "2026-01-02")
        for _, _, meta, body in load.load_pages():  # every fixture page converts
            load.md_to_storage(body, meta["title"], meta["updated"])


class Mismatch(Base):
    def assert_refused(self, *needles):
        rc, out = self.run_load()
        self.assertEqual(rc, 1, out)
        for n in needles:
            self.assertIn(n, out)
        self.assertNotIn("Traceback", out)
        return out

    def test_foreign_summary(self):
        self.st.seed(2, **{"ITS-1": {"summary": "Something else"}})
        self.assert_refused("ITS-1 is not a fixture", "empty project")
        self.assertEqual(self.writes(), [], "refused before any write")

    def test_extra_issue_after_fixtures(self):
        self.st.seed(len(TICKETS))
        self.st.issues["ITS-99"] = {"summary": "stray", "status": "To Do", "assignee": None}
        self.assert_refused("aren't fixtures: ITS-99")
        self.assertEqual(self.writes(), [])

    def test_created_key_differs(self):
        self.st.counter = 5  # ITS-1..4 were created and deleted: keys are burnt
        self.assert_refused("created ITS-5, expected ITS-1", "empty project")
        self.assertEqual(sum(w == ("POST", "/rest/api/3/issue") for w in self.writes()), 1, "stops at once")

    def test_gap(self):
        self.st.seed(3)
        del self.st.issues["ITS-2"]
        self.assert_refused("ITS-2 is missing but ITS-3 exists")
        self.assertEqual(self.writes(), [])

    def test_missing_project_and_issue_types(self):
        self.st.project = False
        self.assert_refused("project ITS not found")
        self.st.project, self.st.types = True, {"Task": "10", "Epic": "11"}
        self.assert_refused("lacks issue types Access Request, Incident, Service Request", "Issue types")
        self.assertEqual(self.writes(), [])


class Idempotent(Base):
    def test_second_run_is_unchanged(self):
        self.assertEqual(self.run_load()[0], 0)
        before = len(self.writes())
        rc, out = self.run_load()
        self.assertEqual((rc, out.strip()), (0, "unchanged"))
        self.assertEqual(len(self.writes()), before, "second run writes nothing")

    def test_resume_fixes_status_and_assignee(self):
        mine_done = next(t for t in TICKETS[:3] if t["mine"] and t["status"] == "Done")
        self.st.seed(3, **{mine_done["key"]: {"status": "To Do", "assignee": None}})
        rc, out = self.run_load()
        self.assertEqual(rc, 0, out)
        self.assertIn(f"updated {mine_done['key']}: assignee nobody → me; status To Do → Done", out)
        self.assertEqual(self.st.issues[mine_done["key"]]["status"], "Done")
        self.assertNotIn("created ITS-1 ", out)
        self.assertIn(f"created ITS-{len(TICKETS)} ", out)


class Robustness(Base):
    def test_redirect_refused(self):
        self.st.fail = (302, "moved")
        rc, out = self.run_load()
        self.assertEqual(rc, 1, out)
        self.assertIn("redirect refused", out)
        self.assertEqual(len(self.st.log), 1, "credential not resent")

    def test_retries_one_429(self):
        self.st.seed(len(TICKETS))
        self.st.throttle = 1
        rc, out = self.run_load("--dry-run")
        self.assertEqual(rc, 0, out)

    def test_stdlib_only(self):
        tree = ast.parse(LOAD.read_text())
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertTrue(mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names))


if __name__ == "__main__":
    unittest.main()
