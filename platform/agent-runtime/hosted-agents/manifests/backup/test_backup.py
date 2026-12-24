"""backup.py on a folder like Open WebUI's: a SQLite database in use, uploads and a cache."""
import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import backup  # noqa: E402


class Backup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.umask, os.umask(0o022))
        self.src, self.dir = pathlib.Path(tmp.name, "data"), pathlib.Path(tmp.name, "backup", "x")
        (self.src / "uploads").mkdir(parents=True)
        (self.src / "cache").mkdir()
        (self.src / "uploads" / "a.txt").write_text("file of Marta")
        (self.src / "cache" / "big").write_text("cached")
        self.db = sqlite3.connect(self.src / "webui.db")
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.sql("create table chat(title text)", "insert into chat values ('kept')")
        self.settings = {"SRC": str(self.src), "DIR": str(self.dir), "NAME": "x", "KEEP": "2", "SKIP": "cache", "REQUIRE": "webui.db"}
        self.clock = 0

    def sql(self, *statements):
        for s in statements:
            self.db.execute(s)
        self.db.commit()

    def run_(self, what, **more):
        self.clock += 1
        with mock.patch.object(backup.time, "gmtime", lambda: (2026, 1, 1, 0, 0, self.clock, 0, 1, 0)):
            return backup.main([what], {**self.settings, **more})

    def copies(self):
        return sorted(p.name for p in self.dir.iterdir())

    def chats(self):
        db = sqlite3.connect(self.src / "webui.db")
        try:
            return [r[0] for r in db.execute("select title from chat")]
        finally:
            db.close()

    def test_a_copy_of_a_database_in_use_comes_back_whole(self):
        self.db.execute("insert into chat values ('not committed')")
        self.run_("backup")
        self.db.rollback()
        self.sql("delete from chat")
        (self.src / "uploads" / "a.txt").unlink()
        (self.src / "uploads" / "later.txt").write_text("x")
        self.db.close()
        self.assertEqual(self.run_("restore"), "restored x-20260101T000001Z.tar.gz")
        self.assertEqual(self.chats(), ["kept"])
        self.assertEqual([p.name for p in (self.src / "uploads").iterdir()], ["a.txt"])
        self.assertEqual((self.src / "cache" / "big").read_text(), "cached")
        self.assertFalse(any((self.src / n).exists() for n in backup.OURS))

    def test_a_restore_can_be_undone_even_after_more_restores(self):
        self.run_("backup")
        self.sql("insert into chat values ('newer')")
        self.db.close()
        self.run_("restore")
        self.assertEqual(self.chats(), ["kept"])
        first, = self.dir.glob("before-restore-*")
        for _ in range(2):  # another restore doesn't replace what the first one saved
            self.run_("restore")
            self.assertEqual(self.chats(), ["kept"])
        self.run_("restore", COPY=first.name)
        self.assertEqual(self.chats(), ["kept", "newer"])

    def test_live_data_that_cannot_be_saved_is_replaced_only_when_forced(self):
        self.run_("backup")
        self.db.close()
        (self.src / "webui.db").write_bytes(b"SQLite format 3\0" + b"x" * 8000)
        with self.assertRaisesRegex(ValueError, "FORCE=1"):
            self.run_("restore")
        self.assertIn(b"xxx", (self.src / "webui.db").read_bytes())
        self.run_("restore", FORCE="1")
        self.assertEqual(self.chats(), ["kept"])

    def test_the_newest_copies_stay_and_only_their_user_reads_them(self):
        for _ in range(3):
            self.run_("backup")
        self.assertEqual(self.copies(), ["x-20260101T000002Z.tar.gz", "x-20260101T000003Z.tar.gz"])
        self.assertEqual({p.stat().st_mode & 0o077 for p in (self.dir, *self.dir.iterdir())}, {0})

    def test_a_failed_backup_leaves_the_copies_alone(self):
        self.run_("backup")
        self.run_("backup")
        good = self.copies()
        self.db.close()
        (self.src / "webui.db").write_bytes(b"SQLite format 3\0" + b"x" * 8000)
        with self.assertRaises((sqlite3.Error, ValueError)):
            self.run_("backup")
        (self.src / "webui.db").unlink()
        with self.assertRaisesRegex(ValueError, "webui.db is missing"):
            self.run_("backup")
        self.assertEqual(self.copies(), good)

    def test_users_files_come_back_whatever_their_names_and_content(self):
        files = {"travel-journal": b"x", "notes-wal": b"y", "draft.tmp": b"z", "Thumbs.db": b"no database",
                 "broken.db": b"SQLite format 3\0" + b"x" * 8000}
        for name, data in files.items():
            (self.src / "uploads" / name).write_bytes(data)
        self.run_("backup")
        for name in files:
            (self.src / "uploads" / name).unlink()
        self.db.close()
        self.run_("restore")
        self.assertEqual({n: (self.src / "uploads" / n).read_bytes() for n in files}, files)
        self.assertEqual([p.name for p in self.src.iterdir() if p.name.startswith("webui.db")], ["webui.db"])

    def test_a_restore_cut_short_at_any_step_brings_the_old_data_back(self):
        self.run_("backup")
        self.sql("insert into chat values ('newer')")
        (self.src / "later.txt").write_text("x")
        self.db.close()
        rename, undo = pathlib.Path.rename, backup.undo
        steps = 0
        for killed in (False, True):  # an error in this run, or a run that never got to tidy up
            for fail_at in range(1, 30):
                self.clock += 1
                calls = [0]
                def broken(path, to, calls=calls, fail_at=fail_at):
                    if pathlib.Path(to).is_relative_to(self.src):
                        calls[0] += 1
                        if calls[0] == fail_at:
                            raise OSError("disk")
                    return rename(path, to)
                quiet = [undo] + [lambda *_: None] if killed else [undo, undo]
                live_undo = iter(quiet)
                try:
                    with mock.patch.object(pathlib.Path, "rename", broken), \
                            mock.patch.object(backup, "undo", lambda *a, live_undo=live_undo: self.undone(next(live_undo), rename, a)):
                        self.run_("restore")
                except OSError:
                    backup.undo(self.src, {"cache"})
                    self.assertEqual(self.chats(), ["kept", "newer"], (killed, fail_at))
                    self.assertTrue((self.src / "later.txt").exists() and (self.src / "cache" / "big").exists())
                    self.assertFalse(any((self.src / n).exists() for n in backup.OURS))
                    steps += 1
                    continue
                break
            self.assertEqual(self.chats(), ["kept"])
            backup.undo(self.src, {"cache"})
            self.run_("restore", COPY=sorted(p.name for p in self.dir.glob("before-restore-*"))[-1])
            self.assertEqual(self.chats(), ["kept", "newer"])
        self.assertGreater(steps, 10)

    @staticmethod
    def undone(undo, rename, args):
        with mock.patch.object(pathlib.Path, "rename", rename):  # the disk works again
            return undo(*args)

    def test_a_restore_that_cannot_work_changes_nothing(self):
        with self.assertRaisesRegex(ValueError, "no copy ''"):
            self.run_("restore")
        self.run_("backup")
        self.db.close()
        (self.dir / "x-cut.tar.gz").write_bytes((self.dir / self.copies()[0]).read_bytes()[:-60])
        for copy in ("nope", "../x", "x-cut.tar.gz"):
            with self.assertRaises((ValueError, EOFError, OSError, backup.tarfile.TarError), msg=copy):
                self.run_("restore", COPY=copy)
        self.assertEqual(self.chats(), ["kept"])
        self.assertFalse(any((self.src / n).exists() for n in backup.OURS))

    def test_a_service_with_no_data_yet_has_an_empty_copy(self):
        self.db.close()
        backup.shutil.rmtree(self.src)
        self.src.mkdir()
        self.run_("backup", REQUIRE="")
        (self.src / "runs.json").write_text("{}")
        self.run_("restore", REQUIRE="")
        self.assertEqual(list(self.src.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
