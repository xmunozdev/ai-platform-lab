#!/usr/bin/env python3
"""How often the judge agrees with the owner's labels. Stdlib only.

    python3 tenants/contoso/evals/judge/calibrate.py [--file calibration.jsonl] [--target 0.85] [--judge-url URL] [--wait 60]

Judges every row of calibration.jsonl (capture.py, labelled by the owner) and prints agreement
overall and per answering model, then each disagreement with the judge's reason. A 429 (the free
tiers' tokens per minute) is asked again after --wait seconds, up to 3 times; a judge error then
counts as a disagreement. Exits 0 at or above --target, 1 below, 2 on bad input: any row without
a "pass"/"fail" label, or no `lab proxy` session (no model is called then).
"""

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge  # noqa: E402

FILE = HERE / "calibration.jsonl"


def load(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    unlabelled = [r.get("id", "?") for r in rows if r.get("label") not in ("pass", "fail")]
    if unlabelled:
        raise ValueError("rows without a pass/fail label: " + ", ".join(unlabelled))
    if not rows:
        raise ValueError(f"{path} has no rows")
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--file", type=Path, default=FILE)
    p.add_argument("--target", type=float, default=0.85, help="minimum agreement (default 0.85)")
    p.add_argument("--judge-url", default=judge.URL, help="OpenAI-compatible base URL of lab proxy")
    p.add_argument("--wait", type=float, default=60, help="seconds before asking again after a 429 (default 60)")
    a = p.parse_args(argv)

    try:
        rows = load(a.file)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    judge.start(True, a.judge_url)

    agree, total, misses = Counter(), Counter(), []
    for r in rows:
        print(f"… {r['id']}", file=sys.stderr, flush=True)
        verdict, model, reason = judge.grade(r["question"], r["reference"], r["answer"], a.judge_url,
                                              waits=[a.wait] * 3)
        total[model] += 1
        if verdict == r["label"]:
            agree[model] += 1
        else:
            misses.append(f"{r['id']}: owner {r['label']}, judge {verdict or 'error'} ({model}): {reason}")

    for model in sorted(total):
        print(f"{model}: {agree[model]}/{total[model]}")
    n, needed = sum(agree.values()), math.ceil(round(a.target * len(rows), 6))
    if misses:
        print("\ndisagreements:\n  " + "\n  ".join(misses))
    print(f"\nagreement: {n}/{len(rows)} (≥ {needed} needed)")
    return 0 if n >= needed else 1


if __name__ == "__main__":
    sys.exit(main())
