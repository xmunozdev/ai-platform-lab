"""Smoke.sh and Response against a stub kubectl that runs `exec` locally and can drop stdin, as the real one does."""
import os, pathlib, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(__file__))
from smoke import STDIN_LOST, Response, Smoke

STUB = """#!/bin/bash
# kubectl --context c -n ns exec [-i] pod -- cmd...: runs cmd; the first $DROPS calls get no stdin.
echo x >>"$CALLS"
while [[ "$1" != -- ]]; do shift; done; shift
if (($(wc -l <"$CALLS") <= DROPS)); then exec "$@" </dev/null; fi
exec "$@"
"""


class Exec(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        (self.dir / "kubectl").write_text(STUB)
        (self.dir / "kubectl").chmod(0o755)
        self.calls, old = self.dir / "calls", dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(PATH=f"{self.dir}:{old['PATH']}", CALLS=str(self.calls), DROPS="0")
        self.s = Smoke.__new__(Smoke)  # no cluster, no exit hooks
        self.s.ctx = "c"

    def sh(self, *args, drops=0, **kw):
        os.environ["DROPS"] = str(drops)
        return self.s.sh("ns/pod", *args, **kw)

    def test_input_and_args_reach_the_script(self):
        body = 'é "$x" \\n %s\nlast\n\n'
        rc, out = self.sh('cat >"$1"; echo "$2"; exit 3', str(self.dir / "got"), "a b", input=body)
        self.assertEqual((rc, out, (self.dir / "got").read_text()), (3, "a b", body))

    def test_lost_stdin_is_sent_again_and_the_script_runs_once(self):
        rc, _ = self.sh('echo run >>"$1"; cat >>"$1"', str(self.dir / "got"), input="ca", drops=2)
        self.assertEqual((rc, (self.dir / "got").read_text()), (0, "run\nca"))
        self.assertEqual(self.calls.read_text().count("x"), 3)

    def test_stdin_lost_every_time_fails_without_running_the_script(self):
        rc, out = self.sh('touch "$1"', str(self.dir / "got"), input="ca", drops=99)
        self.assertEqual((rc, out), (STDIN_LOST, "kubectl exec lost stdin 5 times"))
        self.assertFalse((self.dir / "got").exists())

    def test_without_input(self):
        self.assertEqual(self.sh('echo "$1"', "hi"), (0, "hi"))


class Brief(unittest.TestCase):
    def test_no_answer_shows_curls_error(self):
        self.assertEqual(Response("\n000curl: (77) error setting certificate file: /tmp/ca.pem\ncommand terminated with exit code 77").brief(),
                         "0 curl: (77) error setting certificate file: /tmp/ca.pem")
        self.assertEqual(Response("").brief(), "0 no answer")
        self.assertEqual(Response("<no form with otp>\n0").brief(), "0 <no form with otp>")

    def test_an_answer_shows_status_location_and_title(self):
        r = Response("HTTP/1.1 302 Found\nlocation: https://a/b?code=s3cret\n\n<title>T</title>\n302")
        self.assertEqual(r.brief(), "302 https://a/b T")


if __name__ == "__main__":
    unittest.main()
