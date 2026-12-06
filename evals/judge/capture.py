#!/usr/bin/env python3
"""Capture real answers for the owner to label. Stdlib only.

    python3 evals/judge/capture.py [--runs 2] [--pages URL] [--force]

Runs every case of evals/jira-scout and evals/web-research through OpenCode `--runs` times and
writes one row per answer to calibration.jsonl: id, question, reference, answer and an empty
`label` ("pass"|"fail", set by the owner) and `note`. An agent error is kept as an empty answer
with the error in `note`. Refuses to overwrite an existing file (labels are work) unless --force.
"""

import argparse
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "calibration.jsonl"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--runs", type=int, default=2, help="answers per case (default 2: 30 rows)")
    p.add_argument("--agent", default="contoso-assistant")
    p.add_argument("--opencode", default="opencode", help="OpenCode binary (default: on PATH)")
    p.add_argument("--pages", help="public base URL of web-research pages/ (default: its pages.url)")
    p.add_argument("--timeout", type=int, default=600, help="seconds per answer (default 600)")
    p.add_argument("--force", action="store_true", help="overwrite an existing file")
    a = p.parse_args(argv)

    if a.out.exists() and not a.force:
        print(f"error: {a.out} exists (labels?): --force to overwrite", file=sys.stderr)
        return 2
    scout = module("scout", HERE.parent / "jira-scout" / "run.py")
    web = module("web", HERE.parent / "web-research" / "run.py")
    pages = (a.pages or (web.PAGES_URL.read_text().strip() if web.PAGES_URL.is_file() else "")).rstrip("/")
    if not pages:
        print("error: no pages URL: --pages or evals/web-research/pages.url", file=sys.stderr)
        return 2
    cases = scout.load(scout.GOLDEN) + web.load(web.GOLDEN)

    rows = []
    with tempfile.TemporaryDirectory() as cwd:  # outside the repo, as the runners do
        for run in range(1, a.runs + 1):
            for c in cases:
                rid = f"{c['id']}-{run}"
                print(f"… {rid}", file=sys.stderr, flush=True)
                question = c["question"].replace("{pages}", pages)
                answer, _, error = scout.ask(a.opencode, a.agent, question, a.timeout, cwd)
                rows.append({"id": rid, "question": question, "reference": c["reference"],
                             "answer": "" if error else answer, "label": "",
                             "note": f"agent error: {error}" if error else ""})
    a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"wrote {len(rows)} rows to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
