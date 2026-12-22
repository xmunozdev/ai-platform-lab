#!/usr/bin/env python3
"""Capture real answers for the owner to label. Stdlib only.

    python3 tenants/contoso/evals/judge/capture.py [--runs 2] [--pages URL] [--force | --retry]

Runs every case of tenants/contoso/evals/jira-scout and tenants/contoso/evals/web-research on the hosted agent `--runs` times and
writes one row per answer to calibration.jsonl: id, question, reference, answer and an empty
`label` ("pass"|"fail", set by the owner) and `note`. An agent error is kept as an empty answer
with the error in `note`. Refuses to overwrite an existing file (labels are work) unless --force;
--retry asks again only the rows of the existing file with an agent error and keeps every other row.
"""

import argparse
import importlib.util
import json
import sys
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
    p.add_argument("--url", help="OpenAI-compatible base URL of lab proxy (default: tenants/contoso/evals/judge)")
    p.add_argument("--pages", help="public base URL of web-research pages/ (default: its pages.url)")
    p.add_argument("--timeout", type=int, default=600, help="seconds per answer (default 600)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--force", action="store_true", help="overwrite an existing file")
    mode.add_argument("--retry", action="store_true", help="ask again only the rows with an agent error")
    a = p.parse_args(argv)

    if a.retry and not a.out.exists():
        print(f"error: {a.out} does not exist: nothing to retry", file=sys.stderr)
        return 2
    if a.out.exists() and not (a.force or a.retry):
        print(f"error: {a.out} exists (labels?): --force to overwrite, --retry for agent errors", file=sys.stderr)
        return 2
    scout = module("scout", HERE.parent / "jira-scout" / "run.py")
    web = module("web", HERE.parent / "web-research" / "run.py")
    pages = (a.pages or (web.PAGES_URL.read_text().strip() if web.PAGES_URL.is_file() else "")).rstrip("/")
    if not pages:
        print("error: no pages URL: --pages or tenants/contoso/evals/web-research/pages.url", file=sys.stderr)
        return 2
    cases = scout.load(scout.GOLDEN) + web.load(web.GOLDEN)

    url = a.url or scout.load_judge().URL

    def ask(rid, question, reference):
        print(f"… {rid}", file=sys.stderr, flush=True)
        answer, _, error = scout.ask(url, question, a.timeout)
        return {"id": rid, "question": question, "reference": reference, "answer": "" if error else answer,
                "label": "", "note": f"agent error: {error}" if error else ""}

    if a.retry:
        rows = [json.loads(line) for line in a.out.read_text(encoding="utf-8").splitlines() if line.strip()]
        rows = [ask(r["id"], r["question"], r["reference"]) if failed(r) else r for r in rows]
    else:
        rows = [ask(f"{c['id']}-{run}", c["question"].replace("{pages}", pages), c["reference"])
                for run in range(1, a.runs + 1) for c in cases]
    a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    left = sum(map(failed, rows))
    print(f"wrote {len(rows)} rows to {a.out}" + (f"; {left} with an agent error: --retry" if left else ""))
    return 0


def failed(row):
    return row.get("note", "").startswith("agent error:")


if __name__ == "__main__":
    sys.exit(main())
