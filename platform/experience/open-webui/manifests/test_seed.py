import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import seed

ROWS = json.loads((pathlib.Path(__file__).parent / "models.json").read_text())


class Seed(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "webui.db")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE model (id TEXT PRIMARY KEY, user_id TEXT, base_model_id TEXT, name TEXT, params TEXT, "
                    "meta TEXT, version_id TEXT, is_active BOOLEAN, updated_at BIGINT, created_at BIGINT)")
        con.close()

    def rows(self):
        con = sqlite3.connect(self.db)
        try:
            return {r[0]: r[1:] for r in con.execute("SELECT id, user_id, base_model_id, params, is_active FROM model")}
        finally:
            con.close()

    def test_every_catalog_model_is_a_baseless_active_row_with_its_menus(self):
        seed.seed(self.db, ROWS)
        got = self.rows()
        self.assertEqual(sorted(got), sorted(r["id"] for r in ROWS))
        for r in ROWS:
            owner, base, params, active = got[r["id"]]
            self.assertEqual((owner, base, active), (seed.OWNER, None, 1))
            self.assertEqual(json.loads(params), r["params"])

    def test_a_second_start_changes_nothing_and_a_dropped_model_goes(self):
        seed.seed(self.db, ROWS)
        seed.seed(self.db, ROWS[:1])
        self.assertEqual(sorted(self.rows()), [ROWS[0]["id"]])

    def test_a_row_the_catalog_did_not_write_is_left_alone(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO model (id, user_id, name) VALUES ('mine', 'someone', 'mine')")
        con.commit()
        con.close()
        seed.seed(self.db, ROWS)
        self.assertIn("mine", self.rows())


if __name__ == "__main__":
    unittest.main()
