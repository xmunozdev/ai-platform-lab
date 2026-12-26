import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import ratings

DAY = 86400
NOW = 1_800_000_000
CHAT = {"m1": {"id": "m1", "parentId": None, "role": "user", "content": "EARLIER question"},
        "m2": {"id": "m2", "parentId": "m1", "role": "assistant", "content": "EARLIER answer"},
        "m3": {"id": "m3", "parentId": "m2", "role": "user", "content": "How many holidays do I have?"},
        "m4": {"id": "m4", "parentId": "m3", "role": "assistant",
               "content": '<details type="tool_calls" name="searchConfluence">x</details>\nTwenty\x1b[2J days.'},
        "m5": {"id": "m5", "parentId": "m4", "role": "user", "content": "LATER question"}}


class Ratings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = os.path.join(folder.name, "webui.db")
        self.sql("CREATE TABLE feedback (id TEXT PRIMARY KEY, user_id TEXT, version BIGINT, type TEXT, data JSON, meta JSON, "
                 "snapshot JSON, created_at BIGINT, updated_at BIGINT)")

    def sql(self, *args):
        con = sqlite3.connect(self.db)
        with con:
            rows = con.execute(*args).fetchall()
        con.close()
        return rows

    def rate(self, rid, value=-1, message="m4", age=1, snapshot=None, **data):
        self.sql("INSERT INTO feedback VALUES (?, 'marta-id', 0, 'rating', ?, ?, ?, ?, ?)",
                 (rid, json.dumps({"rating": value, "model_id": "contoso-assistant", **data}), json.dumps({"message_id": message}),
                  snapshot if snapshot is not None else json.dumps({"chat": {"title": "T", "chat": {"history": {"messages": CHAT}}}}),
                  NOW - age * DAY, NOW - age * DAY))

    def test_a_thumbs_down_shows_its_question_and_answer_and_nothing_else_of_the_chat(self):
        self.rate("a", reason="not_factually_correct", comment="It is 23.")
        (got,) = ratings.ratings(self.db)
        self.assertEqual(got, {"id": "a", "date": "2027-01-14", "agent": "contoso-assistant", "rating": "down",
                               "question": "How many holidays do I have?", "answer": "Twenty[2J days.",
                               "reason": "not_factually_correct", "comment": "It is 23.", "earlier": 1})
        for hidden in ("EARLIER", "LATER", "marta-id"):
            self.assertNotIn(hidden, ratings.shown(got) + json.dumps(got))

    def test_a_first_question_has_none_before_it(self):
        self.rate("a", message="m2")
        self.assertEqual(ratings.ratings(self.db)[0]["earlier"], 0)

    def test_thumbs_up_only_with_all(self):
        self.rate("down", age=1)
        self.rate("up", 1, age=2)
        self.assertEqual([r["id"] for r in ratings.ratings(self.db)], ["down"])
        self.assertEqual([r["id"] for r in ratings.ratings(self.db, everything=True)], ["up", "down"])

    def test_a_malformed_rating_is_listed_without_text(self):
        loop = {"m4": {"parentId": "m3"}, "m3": {"parentId": "m4", "content": ["x"]}}
        for i, bad in enumerate(("", "[]", "not json", '{"chat": 3}', json.dumps({"chat": {"chat": {"history": {"messages": loop}}}}))):
            self.rate(str(i), snapshot=bad, comment=7)
        self.assertEqual([(r["question"], r["answer"], r["comment"]) for r in ratings.ratings(self.db)], [("", "", "")] * 5)

    def test_only_old_ratings_expire(self):
        self.rate("old", age=31)
        self.rate("new", age=29)
        self.assertEqual(ratings.expire(self.db, 30, NOW), 1)
        self.assertEqual(self.sql("SELECT id FROM feedback"), [("new",)])


if __name__ == "__main__":
    unittest.main()
