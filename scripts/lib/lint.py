#!/usr/bin/env python3
"""Ruff over all Python of the repo, mypy over platform/catalog/; rules and pinned versions are in lint/.

A finding that is no mistake gets `# noqa: <rule> (<why>)` or `# type: ignore[<code>]  # <why>` on its line.
Usage: lint.py [<repo root>]
"""
import pathlib
import subprocess
import sys

import unit_tests

REPO = pathlib.Path(__file__).resolve().parents[2]
LINT = "scripts/lib/lint"


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else REPO).resolve()
    try:
        python = unit_tests.python_for(REPO, LINT)
    except subprocess.CalledProcessError as e:
        print(f"{' '.join(e.cmd)}\n{e.stdout}")
        return 1
    ruff = [python, "-m", "ruff", "check", "--config", str(REPO / LINT / "ruff.toml"), "--output-format", "concise", "."]
    mypy = [python, "-m", "mypy", "--config-file", str(REPO / LINT / "mypy.ini"), "platform/catalog"]
    failed = False
    for cmd in (ruff, mypy):
        r = subprocess.run(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(r.stdout, end="", flush=True)
        failed |= r.returncode != 0 or "No Python files found" in r.stdout  # Ruff only warns about it
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
