#!/usr/bin/env python3
"""Every unit test of the repo: each `test_*.py` (tracked or new, not ignored) is one suite, run in parallel.

A folder with a `requirements.txt` runs its tests in its own venv with that lock, cached by the lock's hash and the
Python version; the others run on this Python. A suite that fails or finds no test fails the run.
Usage: unit_tests.py [<repo root>]
"""
import concurrent.futures
import fcntl
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

CACHE = pathlib.Path(os.environ.get("XDG_CACHE_HOME") or pathlib.Path.home() / ".cache") / "ai-platform-lab/venvs"


def suites(root):
    files = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "test_*.py", "**/test_*.py"],
                           cwd=root, check=True, capture_output=True, text=True).stdout.split("\0")
    return sorted({pathlib.PurePath(f) for f in files if f and (root / f).exists()})


def python_for(root, folder):
    lock = root / folder / "requirements.txt"
    if not lock.exists():
        return sys.executable
    name = re.sub(r"[^A-Za-z0-9]+", "-", str(folder))
    venv = CACHE / f"{name}@{hashlib.sha256(sys.version.encode() + sys.prefix.encode() + lock.read_bytes()).hexdigest()[:16]}"
    python = venv / "bin/python"
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(f"{venv}.lock", "w") as held:  # another checkout's run may be building the same venv
        fcntl.flock(held, fcntl.LOCK_EX)
        if not (venv / "complete").exists():
            shutil.rmtree(venv, ignore_errors=True)  # an interrupted build
            # --no-deps: the lock names every package, as in the image build.
            for cmd in ([sys.executable, "-m", "venv", str(venv)],
                        [str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-deps", "-r", str(lock)],
                        # A lock bumped package by package can hold versions that exclude each other.
                        [str(python), "-m", "pip", "check", "--disable-pip-version-check"]):
                subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            (venv / "complete").touch()
    return str(python)


def run(root, test, python):
    start = time.monotonic()
    try:
        r = subprocess.run([python.result(), "-m", "unittest", "discover", "-s", str(test.parent), "-p", test.name],
                           cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        out, ok = r.stdout, r.returncode == 0
    except subprocess.CalledProcessError as e:
        out, ok = f"{' '.join(e.cmd)}\n{e.stdout}", False
    ran = re.search(r"^Ran (\d+) tests?", out, re.M)
    return ok and bool(ran) and ran[1] != "0", f"{test} ({ran[1] if ran else 0} tests, {time.monotonic() - start:.0f}s)", out


def main():
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    found, failed, workers = suites(root), 0, max(4, os.cpu_count() or 1)
    with concurrent.futures.ThreadPoolExecutor(workers) as venvs, concurrent.futures.ThreadPoolExecutor(workers) as pool:
        pythons = {f: venvs.submit(python_for, root, f) for f in {t.parent for t in found}}
        for ok, what, out in pool.map(lambda t: run(root, t, pythons[t.parent]), found):
            print(f"ok   {what}" if ok else f"FAIL {what}\n{out}", flush=True)
            failed += not ok
    print(f"unit tests: {len(found)} suites, {failed} failed")
    return int(failed > 0 or not found)


if __name__ == "__main__":
    sys.exit(main())
