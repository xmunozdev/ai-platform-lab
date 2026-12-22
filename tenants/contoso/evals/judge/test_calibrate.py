"""capture.py and calibrate.py against a fake gateway (the hosted agent and judge). No network, no model.

    python3 -m unittest discover -s tenants/contoso/evals/judge -p 'test_*.py'
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from test_judge import GOOD, Gateway

HERE = Path(__file__).resolve().parent


def rows(n=30, wrong=0, backup=0):
    """n labelled rows the fake judge agrees with, except `wrong` mislabelled; `backup` answered by a failover."""
    out = []
    for i in range(n):
        fact = "24 working days" if i % 2 else "23 working days"
        label = "fail" if i % 2 else "pass"
        if i < wrong:
            label = "pass" if label == "fail" else "fail"
        out.append({"id": f"r{i}", "question": "How many vacation days?", "reference": "23 working days",
                    "answer": fact + (" BACKUP" if i >= n - backup else ""), "label": label, "note": ""})
    return out


class Calibrate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        Gateway.status, Gateway.calls, Gateway.busy = 200, [], 0
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def calibrate(self, data):
        f = self.root / "calibration.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in data))
        return subprocess.run([sys.executable, str(HERE / "calibrate.py"), "--file", str(f), "--judge-url", self.url, "--wait", "0"],
                              capture_output=True, text=True, timeout=60)

    def chats(self):
        return [c for c in Gateway.calls if c[0] == "POST"]

    def test_full_agreement_passes_with_per_model_counts(self):
        r = self.calibrate(rows(backup=4))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("agreement: 30/30 (≥ 26 needed)", r.stdout)
        self.assertIn("groq-gpt-oss-120b: 26/26", r.stdout)
        self.assertIn("groq-qwen-27b: 4/4", r.stdout)
        self.assertNotIn("disagreements", r.stdout)

    def test_below_target_fails_and_lists_disagreements(self):
        r = self.calibrate(rows(wrong=5))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("agreement: 25/30 (≥ 26 needed)", r.stdout)
        self.assertIn("r1: owner pass, judge fail (groq-gpt-oss-120b): says 24 days; the reference says 23",
                      r.stdout)
        self.assertIn("r0: owner fail, judge pass (groq-gpt-oss-120b): matches the reference", r.stdout)

    def test_rate_limited_judge_is_asked_again(self):
        Gateway.busy = 3  # three 429s in a row: the third retry is answered
        r = self.calibrate(rows())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("agreement: 30/30", r.stdout)
        self.assertIn("judge 429: asking again in 0 s", r.stderr)

    def test_judge_still_rate_limited_after_3_tries_is_an_error(self):
        Gateway.busy = 4
        r = self.calibrate(rows())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("agreement: 29/30", r.stdout)
        self.assertIn("r0: owner pass, judge error (-): judge error: HTTP 429", r.stdout)

    def test_unlabelled_row_exits_2_before_any_model_call(self):
        data = rows()
        data[3]["label"] = ""
        r = self.calibrate(data)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("without a pass/fail label: r3", r.stderr)
        self.assertEqual(Gateway.calls, [])

    def test_no_proxy_session_exits_2(self):
        Gateway.status = 401
        r = self.calibrate(rows())
        self.assertEqual(r.returncode, 2)
        self.assertIn("run lab login", r.stderr)
        self.assertEqual(self.chats(), [])


class Capture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        Gateway.status, Gateway.calls = 200, []
        Gateway.answers = {**GOOD, "How do I request a laptop?": {"status": 429, "error": "rate limited"}}
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.out = self.root / "calibration.jsonl"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def capture(self, *args):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
        return subprocess.run([sys.executable, str(HERE / "capture.py"), "--out", str(self.out), "--url", url,
                               "--pages", "https://pages.example", *args], capture_output=True, text=True, timeout=60)

    def test_writes_30_unlabelled_rows_from_both_sets(self):
        r = self.capture()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wrote 30 rows", r.stdout)
        data = {d["id"]: d for d in map(json.loads, self.out.read_text().splitlines())}
        self.assertEqual(len(data), 30)
        self.assertTrue(all(d["label"] == "" for d in data.values()))
        self.assertEqual(data["vacaciones-dias-2"]["answer"], "23 días laborables (Confluence: Vacation policy).")
        self.assertTrue(data["vacaciones-dias-1"]["reference"].startswith("23 working days"))
        self.assertIn("https://pages.example/zentravo-release-notes.txt", data["pages-unknown-1"]["question"])
        self.assertEqual((data["laptop-request-1"]["answer"], data["laptop-request-1"]["note"]),
                         ("", "agent error: HTTP 429: rate limited"))

    def test_retry_asks_only_failed_rows_and_keeps_the_rest(self):
        self.capture()
        Gateway.answers = GOOD
        Gateway.calls = []
        kept = '{"id": "kept-1", "question": "q", "reference": "r", "answer": "a", "label": "pass", "note": ""}\n'
        self.out.write_text(kept + self.out.read_text())
        r = self.capture("--retry")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.chats()), 2)  # laptop-request-1 and -2 only
        data = {d["id"]: d for d in map(json.loads, self.out.read_text().splitlines())}
        self.assertEqual(len(data), 31)
        self.assertEqual(data["kept-1"]["label"], "pass")
        self.assertEqual(data["laptop-request-1"]["note"], "")
        self.assertTrue(data["laptop-request-1"]["answer"])
        self.assertNotIn("agent error", r.stdout)

    def test_retry_reports_rows_still_failing(self):
        self.capture()
        r = self.capture("--retry")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2 with an agent error: --retry", r.stdout)

    def chats(self):
        return [c for c in Gateway.calls if c[0] == "POST"]

    def test_does_not_overwrite_labels(self):
        self.out.write_text('{"id": "x", "label": "pass"}\n')
        r = self.capture()
        self.assertEqual(r.returncode, 2)
        self.assertIn("--force", r.stderr)
        self.assertIn('"label": "pass"', self.out.read_text())


if __name__ == "__main__":
    unittest.main()
