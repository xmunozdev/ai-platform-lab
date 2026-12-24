"""Backup and restore of a service's data folder (the workflow runner's and Open WebUI's), in ns agents.

    backup.py backup     one consistent copy of $SRC as $DIR/$NAME-<UTC time>.tar.gz; the $KEEP newest stay. SQLite files
                         are copied through SQLite, so a running service can go on writing. A failed run changes
                         nothing but its own unfinished file.
    backup.py restore    puts $SRC back as in $COPY (a file name in $DIR; empty: the newest). The service must be stopped
                         (scripts/restore.sh does it). What it replaces is kept as before-restore-<UTC time>.tar.gz
                         (the 3 newest); if that can't be saved it stops, unless $FORCE is set.

$REQUIRE (optional): a file that must be there, else the copy is not one. $SKIP (optional): top-level names left out and
left alone, comma-separated. Standard library only.
"""
import os
import pathlib
import shutil
import sqlite3
import sys
import tarfile
import time

SIDE_FILES = ("-wal", "-shm", "-journal")  # SQLite's own, already in the copy
STAGE, PLACING, REPLACED, TRASH = OURS = (".restoring", ".placing", ".replaced", ".trash")  # of a restore, in $SRC


def is_sqlite(path):
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\0"
    except FileNotFoundError:
        return False


def entries(src, skip):
    """The files to copy, relative to src: the databases first, so that what they name is copied after them."""
    files = [p for p in sorted(src.rglob("*"))
             if p.relative_to(src).parts[0] not in {*skip, *OURS} and p.is_file() and not p.is_symlink()]
    databases = {p for p in files if is_sqlite(p)}
    side = {p.with_name(p.name + end) for p in databases for end in SIDE_FILES}
    return [(p.relative_to(src), p in databases) for p in sorted(files, key=lambda p: p not in databases) if p not in side]


def snapshot(db, to):
    """A consistent copy of a SQLite file that may be in use."""
    to.unlink(missing_ok=True)
    source, copy = sqlite3.connect(db, timeout=30), sqlite3.connect(to)
    try:
        source.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError(f"{db.name} is damaged")
    finally:
        source.close()
        copy.close()


def pack(src, archive, skip, require=""):
    """Writes src to `archive` whole, or not at all. Only a damaged `require` fails it: any other file goes in as it is."""
    unfinished, db = archive.parent / ".unfinished", archive.parent / ".snapshot.db"
    names = set()
    try:
        with tarfile.open(unfinished, "w:gz") as tar:
            for rel, database in entries(src, skip):
                path = src / rel
                try:
                    if database or str(rel) == require:
                        try:
                            snapshot(path, db)
                            path = db
                        except (ValueError, sqlite3.Error):
                            if str(rel) == require:
                                raise
                    tar.add(path, arcname=str(rel))
                    names.add(str(rel))
                except FileNotFoundError:
                    pass  # deleted since it was listed
        if require and require not in names:
            raise ValueError(f"{require} is missing")
        with tarfile.open(unfinished) as tar:  # readable to its end
            if {m.name for m in tar} != names:
                raise ValueError("the copy is not complete")
        with open(unfinished, "rb") as f:
            os.fsync(f.fileno())
        unfinished.rename(archive)
    finally:
        unfinished.unlink(missing_ok=True)
        db.unlink(missing_ok=True)


def copies(folder, name):
    return sorted(folder.glob(f"{name}-*.tar.gz"))


def stamp():
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def rotate(folder, name, keep):
    for old in copies(folder, name)[:-keep]:
        old.unlink()


def backup(src, folder, name, keep, skip, require):
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / f"{name}-{stamp()}.tar.gz"
    pack(src, archive, skip, require)
    rotate(folder, name, keep)
    return f"saved {archive.name}; {len(copies(folder, name))} copies kept"


def drop(path):
    shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink(missing_ok=True)


def live(src, skip):
    return [p for p in src.iterdir() if p.name not in {*skip, *OURS}]


def swap(src, skip):
    """Puts what is in STAGE in place of the live data. Until REPLACED is renamed, undo() brings the old data back."""
    (src / REPLACED).mkdir()
    for old in live(src, skip):
        old.rename(src / REPLACED / old.name)
    (src / STAGE).rename(src / PLACING)
    for new in list((src / PLACING).iterdir()):
        new.rename(src / new.name)
    (src / REPLACED).rename(src / TRASH)


def undo(src, skip):
    """The old data back in place, if a swap (this one, or one of a run that was killed) didn't finish."""
    if (src / REPLACED).exists():
        for new in live(src, skip) if (src / PLACING).exists() else ():
            drop(new)
        for old in list((src / REPLACED).iterdir()):
            drop(src / old.name)
            old.rename(src / old.name)
    for left in OURS:
        shutil.rmtree(src / left, ignore_errors=True)


def restore(src, folder, name, copy, skip, require, force):
    have = copies(folder, name)
    archive = folder / copy if copy else have[-1] if have else None
    if archive is None or archive.parent != folder or not archive.is_file():
        raise ValueError(f"no copy '{copy}'; there are: {', '.join(sorted(p.name for p in folder.glob('*.tar.gz')))}")
    undo(src, skip)
    try:
        with tarfile.open(archive) as tar:
            tar.extractall(src / STAGE, filter="data")
        (src / STAGE).mkdir(exist_ok=True)  # a copy of an empty folder
        if require and not (src / STAGE / require).is_file():
            raise ValueError(f"{archive.name} holds no {require}")
        try:
            pack(src, folder / f"before-restore-{stamp()}.tar.gz", skip, require)
            rotate(folder, "before-restore", 3)
        except (OSError, ValueError, sqlite3.Error) as e:
            if not force:
                raise ValueError(f"the data as it is can't be saved ({e}): stopped (FORCE=1 goes on without)") from e
        swap(src, skip)
    finally:
        undo(src, skip)
    return f"restored {archive.name}"


def main(argv, settings):
    os.umask(0o077)  # chats and workflow results: only this user reads them
    src, folder = pathlib.Path(settings["SRC"]), pathlib.Path(settings["DIR"])
    skip = {"lost+found", *filter(None, settings.get("SKIP", "").split(","))}
    if argv == ["backup"]:
        return backup(src, folder, settings["NAME"], int(settings["KEEP"]), skip, settings.get("REQUIRE", ""))
    if argv == ["restore"]:
        return restore(src, folder, settings["NAME"], settings.get("COPY", ""), skip, settings.get("REQUIRE", ""),
                       settings.get("FORCE", ""))
    raise ValueError("backup.py backup|restore")


if __name__ == "__main__":
    try:
        print(main(sys.argv[1:], os.environ), flush=True)
    except (OSError, ValueError, sqlite3.Error, tarfile.TarError, EOFError) as e:
        sys.exit(f"{e.__class__.__name__}: {e}")
