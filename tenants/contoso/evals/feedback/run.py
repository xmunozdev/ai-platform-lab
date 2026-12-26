#!/usr/bin/env python3
"""Run the golden cases made from thumbs-down answers (add.py), with jira-scout's runner and its options (laptop).

    python3 tenants/contoso/evals/feedback/run.py [--only ID ...] [--show] [--judge]

Every case must pass unless --min says otherwise. --judge also compares each answer with the right one the owner wrote.
"""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "golden.jsonl"


def main(argv, golden=GOLDEN):
    count = sum(bool(line.strip()) for line in golden.read_text(encoding="utf-8").splitlines())
    if not count:
        print("no cases yet: add.py makes them from thumbs-down answers")
        return 0
    spec = importlib.util.spec_from_file_location("jira_scout_run", HERE.parent / "jira-scout" / "run.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    only = argv[argv.index("--only") + 1:] if "--only" in argv else []
    picked = next((i for i, a in enumerate(only) if a.startswith("--")), len(only))
    return runner.main(["--golden", str(golden), "--min", str(picked or count), *argv])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
