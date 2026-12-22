"""Seeds Open WebUI's model rows (the web chat's per-server On/Off menus, generated from the catalog by
platform/catalog/hosted.py into models.json) into its SQLite DB (table `model`, v0.13.3), then exits.
Model controls live only in that table (no env var sets them), so the pod's start command runs this
beside Open WebUI: it waits until /health answers (migrations are done by then) and upserts every row,
each start. A row has no base model: it overrides the gateway's model of the same id, and
BYPASS_MODEL_ACCESS_CONTROL keeps it visible to every user. Rows it wrote earlier for a model the
catalog no longer lists are removed. Standard library only.
"""
import json
import os
import sqlite3
import sys
import time
import urllib.request

OWNER = "contoso-catalog"
DB = os.environ.get("DB", os.path.join(os.environ.get("DATA_DIR", "/app/backend/data"), "webui.db"))
ROWS = os.environ.get("ROWS", "/seed/models.json")
HEALTH = os.environ.get("HEALTH", "http://127.0.0.1:8080/health")


def seed(db, rows, now=None):
    now = int(now or time.time())
    con = sqlite3.connect(db, timeout=30)
    try:
        with con:
            for r in rows:
                con.execute(
                    "INSERT INTO model (id, user_id, base_model_id, name, params, meta, is_active, updated_at, created_at) "
                    "VALUES (?, ?, NULL, ?, ?, ?, 1, ?, ?) ON CONFLICT(id) DO UPDATE SET base_model_id = NULL, "
                    "name = excluded.name, params = excluded.params, meta = excluded.meta, is_active = 1, "
                    "updated_at = excluded.updated_at",
                    (r["id"], OWNER, r["name"], json.dumps(r["params"]), json.dumps(r["meta"]), now, now))
            keep = [r["id"] for r in rows]
            con.execute(f"DELETE FROM model WHERE user_id = ? AND id NOT IN ({','.join('?' * len(keep))})", (OWNER, *keep))
    finally:
        con.close()


def healthy():
    try:
        with urllib.request.urlopen(HEALTH, timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def main():
    with open(ROWS) as f:
        rows = json.load(f)
    for _ in range(300):
        if healthy():
            break
        time.sleep(2)
    else:
        sys.exit("seed: Open WebUI never became healthy")
    seed(DB, rows)
    print(f"seed: {len(rows)} model row(s) written", flush=True)


if __name__ == "__main__":
    main()
