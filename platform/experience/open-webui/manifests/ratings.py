"""The web chat's ratings (the thumbs under an answer), in Open WebUI's SQLite DB (table `feedback`, v0.13.3), where each is
kept with a copy of its whole chat. Nobody is an Open WebUI admin, so its own ratings page is out of reach.

    ratings.py list [--all] [--json]   the thumbs-down ratings, oldest first (--all: thumbs-up too): only the rated question
                                       and answer, never the rest of the chat. Reads only. --json: one object a line.
    ratings.py expire                  deletes the ratings untouched for $KEEP_DAYS days (default 30); the chats stay.

Standard library only.
"""
import contextlib
import json
import os
import re
import sqlite3
import sys
import time

DB = os.environ.get("DB", os.path.join(os.environ.get("DATA_DIR", "/app/backend/data"), "webui.db"))
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "30"))
TOOL_ENTRY = re.compile(r'<details type="tool_calls"[^>]*>.*?</details>\n?', re.S)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # a chat's text can't drive the reader's terminal


def loaded(text):
    """A JSON column as a dict (the browser wrote it: anything else counts as empty)."""
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def part(value, *keys):
    """The dict at `keys` inside value, {} if there is none."""
    for k in keys:
        value = value.get(k) if isinstance(value, dict) else None
    return value if isinstance(value, dict) else {}


def said(message):
    """What a message says, without the web chat's tool entries."""
    text = message.get("content")
    return CONTROL.sub("", TOOL_ENTRY.sub("", text)).strip() if isinstance(text, str) else ""


def rating(row):
    """What is listed of one rating; `earlier`: how many questions the chat had before the rated one."""
    rid, data, meta, snapshot, updated = row
    data, meta = loaded(data), loaded(meta)
    messages = part(loaded(snapshot), "chat", "chat", "history", "messages")
    answer = part(messages, str(meta.get("message_id")))
    question = part(messages, str(answer.get("parentId")))
    earlier, seen, at = 0, set(), question
    while at.get("parentId") and at["parentId"] not in seen:
        seen.add(at["parentId"])
        at = part(messages, str(at["parentId"]))
        earlier += at.get("role") == "user"
    word = lambda v: CONTROL.sub("", v).strip() if isinstance(v, str) else ""
    return {"id": rid, "date": time.strftime("%Y-%m-%d", time.gmtime(updated or 0)), "agent": word(data.get("model_id")),
            "rating": "down" if str(data.get("rating")) == "-1" else "up", "question": said(question), "answer": said(answer),
            "reason": word(data.get("reason")), "comment": word(data.get("comment")), "earlier": earlier}


def ratings(db, everything=False):
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)) as con:
        rows = con.execute("SELECT id, data, meta, snapshot, updated_at FROM feedback WHERE type = 'rating' "
                           "ORDER BY updated_at, id").fetchall()
    return [r for r in map(rating, rows) if everything or r["rating"] == "down"]


def expire(db, days=KEEP_DAYS, now=None):
    """How many ratings it deleted."""
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=rw", uri=True, timeout=30)) as con, con:
        con.execute("PRAGMA secure_delete = ON")  # overwrites the chat copies in the file
        return con.execute("DELETE FROM feedback WHERE updated_at < ?", (int(now or time.time()) - days * 86400,)).rowcount


def shown(r):
    lines = [f"{r['date']}  {r['agent']}  thumbs {r['rating']}  {r['id']}"]
    lines += [f"  {k}: " + r[k].replace("\n", "\n    ") for k in ("question", "answer", "reason", "comment") if r[k]]
    if r["earlier"]:
        lines.append(f"  ({r['earlier']} earlier question(s) in this chat, not shown)")
    return "\n".join(lines)


def main(argv):
    if argv == ["expire"]:
        gone = expire(DB)
        if gone:
            print(f"ratings: {gone} older than {KEEP_DAYS} days deleted", flush=True)
    elif argv[:1] == ["list"] and set(argv[1:]) <= {"--all", "--json"}:
        found = ratings(DB, "--all" in argv)
        if "--json" in argv:
            print("".join(json.dumps(r) + "\n" for r in found), end="")
        else:
            print("\n\n".join(map(shown, found)) or "no ratings")
    else:
        sys.exit("ratings.py list [--all] [--json] | expire")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except sqlite3.Error as e:
        sys.exit(f"ratings: {e.__class__.__name__}: {e}")
