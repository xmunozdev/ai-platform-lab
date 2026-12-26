"""The feedback set's format, and add.py and run.py on fixed ratings. No network, no model.

    python3 -m unittest discover -s tenants/contoso/evals/feedback -p 'test_*.py'
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import add
import run


def rating(rid="r1", **over):
    return {"id": rid, "date": "2027-01-14", "agent": add.AGENT, "rating": "down", "question": "How many holidays do I have?",
            "answer": "BAD ANSWER for marta", "reason": "other", "comment": "SECRET comment", "earlier": 0, **over}


KEEP = ["k", "", "Vacation policy", "", "23 working days a year.", "y"]


class Golden(unittest.TestCase):
    def test_every_case_can_be_scored_and_is_fit_for_a_public_repository(self):
        cases, known = add.cases(add.GOLDEN), add.known_sources()
        for c in cases:
            self.assertEqual(add.problem(c, known), "", c.get("id"))
        self.assertEqual(len({c["id"] for c in cases}), len(cases), "ids must be unique")


class Add(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.golden, self.seen, self.said = Path(folder.name) / "g.jsonl", Path(folder.name) / "lab/seen", []
        self.golden.touch()

    def review(self, ratings, answers):
        answers = iter(answers)
        add.review(ratings, self.golden, self.seen, ask=lambda _: next(answers), say=self.said.append)
        self.assertEqual(list(answers), [], "questions not asked")
        return add.cases(self.golden)

    def test_a_kept_one_is_a_case_without_the_answer_comment_or_user(self):
        got = self.review([rating()], KEEP)
        self.assertEqual(got, [{"id": "how-many-holidays-do-i-have", "question": "How many holidays do I have?", "lang": "en",
                                "expect_sources": ["Vacation policy"], "expect_unknown": False, "reference": "23 working days a year."}])
        for hidden in ("BAD ANSWER", "marta", "SECRET", "r1"):
            self.assertNotIn(hidden, self.golden.read_text())

    def test_nothing_is_written_unless_the_preview_is_confirmed(self):
        self.assertEqual(self.review([rating()], [*KEEP[:-1], ""]), [])
        self.assertIn('"reference": "23 working days a year."', "\n".join(self.said))
        self.assertEqual(len(self.review([rating()], KEEP)), 1, "it comes up again")

    def test_skipped_and_kept_ones_are_not_asked_again_and_later_ones_are(self):
        self.review([rating("a"), rating("b"), rating("c")], ["s", *KEEP, "l"])
        self.assertEqual(len(self.review([rating("a"), rating("b"), rating("c")], KEEP)), 2)

    def test_a_question_from_the_middle_of_a_chat_is_flagged_and_can_be_reworded(self):
        got = self.review([rating(question="And how many?", earlier=2)], ["k", "¿Cuántas vacaciones tengo?", "", "No source says it.", "y"])
        self.assertTrue(any("after 2 other question" in t for t in self.said))
        self.assertEqual((got[0]["question"], got[0]["lang"], got[0]["expect_unknown"]), ("¿Cuántas vacaciones tengo?", "es", True))

    def test_only_the_read_only_assistants_answers_count(self):
        self.assertEqual(self.review([rating(agent="contoso-coder"), rating("w", agent="workflow-leave-request"), rating("u", rating="up")], []), [])

    def test_an_unknown_source_is_asked_again_and_an_email_is_refused(self):
        self.assertEqual(self.review([rating()], ["k", "", "Nope", "ITS-1", "", "Ask x@contoso.example", ]), [])
        self.assertTrue(any("no such source" in t for t in self.said) and any("email" in t for t in self.said))

    def test_two_cases_with_the_same_words_get_two_ids(self):
        self.assertEqual([c["id"][-2:] for c in self.review([rating("a"), rating("b")], KEEP * 2)], ["ve", "-2"])

    def test_the_ratings_leave_the_vm_and_no_copy_stays_there(self):
        calls = []
        text = add.fetch("me@vm.test", run=lambda cmd, **_: calls.append(cmd) or SimpleNamespace(stdout="{}\n"))
        self.assertEqual((text, calls[0][:3]), ("{}\n", ["ssh", "-t", "me@vm.test"]))
        self.assertIn(f"rm -f {add.REMOTE}", calls[1][-1])


class Run(unittest.TestCase):
    def test_an_empty_set_says_so(self):
        with tempfile.NamedTemporaryFile() as f, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(run.main([], Path(f.name)), 0)
        self.assertIn("no cases yet", out.getvalue())

    def test_every_case_must_pass(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            path = Path(d) / "g.jsonl"
            path.write_text("".join(json.dumps({"id": i, "question": "Q", "lang": "en", "expect_sources": ["ITS-1"], "expect_unknown": False,
                                                "reference": "A"}) + "\n" for i in "ab"))
            self.assertEqual(run.main(["--url", "http://127.0.0.1:1"], path), 1)
            self.assertEqual(run.main(["--url", "http://127.0.0.1:1", "--only", "a", "--show"], path), 1)
        self.assertIn("score: 0/2 (min 2)", out.getvalue())
        self.assertIn("score: 0/1 (min 1)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
