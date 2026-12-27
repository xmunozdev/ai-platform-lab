"""owner_secrets.py against a fake kubectl that keeps objects in a file and logs each command line."""
import base64
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import owner_secrets as o

FAKE = '''#!%s
import base64, json, os, sys
a, path = sys.argv[1:], os.environ["STORE"]
with open(path + ".log", "a") as f: f.write(" ".join(a) + "\\n")
db = json.load(open(path)) if os.path.exists(path) else {}
if "broken" in os.environ.get("MODE", "") and "secret" in a: sys.exit("connection refused")
def put(name, d):
    if "full" in os.environ.get("MODE", ""): sys.exit("quota exceeded: " + json.dumps(d))
    b64 = {k: base64.b64encode(v.encode()).decode() for k, v in d.get("stringData", {}).items()}
    db[name] = {**db.get(name, {}), **b64, **d.get("data", {})}
    json.dump(db, open(path, "w"))
if a[:2] == ["get", "namespaces"]: print("\\n".join("namespace/" + n for n in os.environ["NAMESPACES"].split()))
elif "get" in a:
    name = a[1] + "/" + a[4]
    if name in db: print(json.dumps({"data": db[name]}))
elif a[0] == "create":
    d = json.load(sys.stdin); name = d["metadata"]["namespace"] + "/" + d["metadata"]["name"]
    if name in db: sys.exit("AlreadyExists")
    put(name, d)
elif "patch" in a: put(a[1] + "/" + a[4], json.load(sys.stdin))
else: sys.exit("unexpected " + " ".join(a))
''' % sys.executable

ID = "11111111-2222-3333-4444-555555555555"


class OwnerSecrets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        (self.dir / "kubectl").write_text(FAKE)
        (self.dir / "kubectl").chmod(0o755)
        (self.dir / "app.pem").write_text("-----BEGIN RSA PRIVATE KEY-----\ntyped-pem\n")
        # One answer per question, in order: a service's answers are its lines.
        self.answers = {
            "Groq": ["typed-groq"], "Gemini": ["typed-gemini"], "OpenRouter": ["typed-openrouter"],
            "Atlassian": ["typed@contoso.example", "typed-atlassian", ID], "GitHub sign-in": ["typed-id", "typed-idp"],
            "Grafana Cloud (send)": ["https://typed.example/otlp", "123", "typed-write"],
            "Grafana Cloud (read)": ["https://typed.example/api/prom", "124", "https://typed-logs.example", "125", "glc_typed"],
            "Hub portal's GitHub App": ["126", "127", str(self.dir / "app.pem")], "Penpot": ["typed-penpot", ID]}

    def run_it(self, lines=(), **env):
        r = subprocess.run([sys.executable, o.__file__], input="".join(f"{line}\n" for line in lines), text=True, capture_output=True, check=False,
                           env={**os.environ, "KUBECTL": str(self.dir / "kubectl"), "STORE": str(self.dir / "db"), "OWNER_SECRETS_WAIT": "0",
                                "NAMESPACES": " ".join({p.split("/")[0] for p in o.places()}), **env})
        return r.returncode, r.stdout + r.stderr

    def db(self):
        raw = json.loads((self.dir / "db").read_text())
        return {f"{name}/{k}": v if name == o.SETTINGS else base64.b64decode(v).decode() for name, data in raw.items() for k, v in data.items()}

    def all_answers(self):
        return [line for service in o.ASKED for line in self.answers[service.name]]

    def test_first_run_creates_everything_and_shows_no_value(self):
        rc, out = self.run_it(self.all_answers())
        db, log = self.db(), (self.dir / "db.log").read_text()
        self.assertEqual((rc, set(db)), (0, set(o.places())), out)
        for _, same in o.GENERATED:
            self.assertEqual(len({db[p] for p in same}), 1, same)
        self.assertEqual(db["platform/atlassian-mcp/authorization"], o.basic("typed@contoso.example", "typed-atlassian"))
        self.assertEqual(db["portal/hub-portal-github/private-key"], "-----BEGIN RSA PRIVATE KEY-----\ntyped-pem\n")
        self.assertEqual(len(db["portal/hub-portal-oauth/cookie-secret"]), 32)
        for place, value in db.items():
            if value not in ("admin", "lab-bootstrap"):
                self.assertNotIn(value, out + log, place)
        self.assertNotIn("typed-atlassian", out + log)

    def test_second_run_changes_and_asks_nothing(self):
        self.run_it(self.all_answers())
        before = self.db()
        rc, out = self.run_it(["another", "another"])
        self.assertEqual((rc, self.db()), (0, before))
        self.assertNotIn("Enter skips", out)
        self.assertIn("created (0)", out)

    def test_a_skipped_service_starts_with_placeholders_and_is_asked_again(self):
        rc, out = self.run_it()  # no answer to anything
        db = self.db()
        self.assertEqual(rc, 0, out)
        self.assertEqual(db["identity/keycloak-github-idp/client-secret"], o.UNSET)
        self.assertNotIn("portal/hub-portal-grafana/url", db)
        self.assertIn("Off until you run this again", out)
        self.assertIn("the design tool", out)
        rc, out = self.run_it(self.all_answers())
        self.assertEqual((rc, self.db()["identity/keycloak-github-idp/client-secret"]), (0, "typed-idp"))
        self.assertIn("delete job keycloak-realm-contoso", out)
        self.assertNotIn("Off until", out)

    def test_half_an_answer_or_a_wrong_one_stores_nothing_of_that_service(self):
        lines = ["", "", "", "typed@contoso.example", "typed-atlassian", "not a site id", ""]
        self.run_it(lines)
        self.assertEqual(self.db()["platform/atlassian-mcp/authorization"], o.basic(o.UNSET, o.UNSET))

    def test_every_placeholder_is_there_before_the_first_question(self):
        env = {**os.environ, "KUBECTL": str(self.dir / "kubectl"), "STORE": str(self.dir / "db"),
               "NAMESPACES": " ".join({p.split("/")[0] for p in o.places()})}
        with subprocess.Popen([sys.executable, "-u", o.__file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as p:
            for line in p.stdout:
                if "API key" in line:
                    break
            p.kill()
        db = self.db()
        for service in o.ASKED:
            for part in service.parts:
                self.assertEqual(db.get(part.place, ""), part.placeholder)

    def test_a_file_that_is_no_private_key_is_refused(self):
        (self.dir / "notes.txt").write_text("typed-notes")
        lines = [*[""] * 7, "126", "127", str(self.dir / "notes.txt"), str(self.dir / "app.pem"), ""]
        rc, out = self.run_it(lines)
        self.assertEqual((rc, self.db()["portal/hub-portal-github/private-key"]), (0, "-----BEGIN RSA PRIVATE KEY-----\ntyped-pem\n"), out)
        self.assertIn("holds no private key", out)

    def test_a_failed_write_shows_no_value(self):
        rc, out = self.run_it(MODE="full")
        self.assertEqual(rc, 1)
        self.assertNotIn("stringData", out)

    def test_a_shared_value_missing_in_one_place_is_copied(self):
        self.run_it()
        raw = json.loads((self.dir / "db").read_text())
        kept = raw["identity/keycloak-open-webui"]["client-secret"]
        del raw["agents/open-webui-oidc"]
        (self.dir / "db").write_text(json.dumps(raw))
        self.run_it()
        self.assertEqual(json.loads((self.dir / "db").read_text())["agents/open-webui-oidc"]["client-secret"], kept)

    def test_shared_values_that_differ_are_named_and_left(self):
        self.run_it()
        raw = json.loads((self.dir / "db").read_text())
        raw["agents/open-webui-oidc"]["client-secret"] = base64.b64encode(b"other").decode()
        (self.dir / "db").write_text(json.dumps(raw))
        rc, out = self.run_it()
        self.assertEqual((rc, self.db()["agents/open-webui-oidc/client-secret"]), (1, "other"))
        self.assertIn("agents/open-webui-oidc/client-secret", out.split("must hold the same")[1])

    def test_a_cluster_that_cannot_be_read_or_has_no_namespaces_gets_nothing(self):
        for env in ({"MODE": "broken"}, {"NAMESPACES": "default"}):
            self.assertEqual(self.run_it(**env)[0], 1)
            self.assertFalse((self.dir / "db").exists())


if __name__ == "__main__":
    unittest.main()
