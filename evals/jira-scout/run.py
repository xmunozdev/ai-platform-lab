#!/usr/bin/env python3
"""Run the jira-scout golden set through OpenCode (laptop, or CI under evals/ci_proxy.py). Stdlib only.

    python3 evals/jira-scout/run.py [--min 8] [--only ID ...] [--show] [--judge]

For each case in golden.jsonl it runs `opencode run --agent contoso-assistant --format json <question>`
and scores the answer: a case passes when every expected source is cited (Jira key or
Confluence page title), or, for `expect_unknown`, when the answer says it doesn't know.
With --judge, a case that passes also needs a `pass` from the LLM judge (evals/judge) against
the case's `reference`. Prints a table and the score; exits 1 when the score is below --min,
2 on bad input or no `lab proxy` session.
"""

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "golden.jsonl"
DASHES = str.maketrans({"–": "-", "—": "-", "‐": "-", "’": "'", "‘": "'"})
UNKNOWN = re.compile(r"\b(i\s+(?:don't|do\s+not)\s+know|no\s+lo\s+s[eé])\b")
KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
FIELDS = {"id", "question", "lang", "expect_sources", "expect_unknown", "reference"}
TRACE_CHARS = 300  # of each tool result in --show


def load_judge():
    spec = importlib.util.spec_from_file_location("judge", HERE.parent / "judge" / "judge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def norm(text):
    """Casefold, straight dashes and apostrophes, single spaces: how titles and answers are compared."""
    return " ".join(text.translate(DASHES).casefold().split())


def cited(source, answer):
    if KEY.match(source):  # ITS-1 must not match ITS-10
        return re.search(rf"(?<![A-Za-z0-9-]){re.escape(source)}(?!\d)", answer) is not None
    return norm(source) in norm(answer)


def says_unknown(answer):
    return UNKNOWN.search(norm(answer)) is not None


def load(path):
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for c in cases:
        missing = FIELDS - set(c)
        if missing:
            raise ValueError(f"case {c.get('id', '?')}: missing {sorted(missing)}")
    return cases


def ask(opencode, agent, question, timeout, cwd, trace=None):
    """Return (answer text, tool names, error or None) for one `opencode run`; `trace`, if a list,
    gets one line per tool call: name, status, the start of its output or error."""
    cmd = [opencode, "run", "--agent", agent, "--format", "json", question]
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return "", [], f"{opencode} not found on PATH"
    except subprocess.TimeoutExpired:
        return "", [], f"timeout after {timeout}s"
    texts, tools, errors = [], [], []
    for line in r.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        part = ev.get("part") or {}
        if ev.get("type") == "text":
            texts.append(part.get("text", ""))
        elif ev.get("type") == "tool_use":
            tools.append(part.get("tool", "?"))
            if trace is not None:
                state = part.get("state") or {}
                out = " ".join(str(state.get("error") or state.get("output") or "").split())
                trace.append(f"{tools[-1]} {state.get('status', '?')}: {out[:TRACE_CHARS]}")
        elif ev.get("type") == "error":
            err = ev.get("error") or {}
            errors.append(str((err.get("data") or {}).get("message") or err.get("name") or err))
    if r.returncode != 0 and not errors:
        errors.append(f"exit {r.returncode}: {(r.stderr.strip().splitlines() or [''])[-1][:120]}")
    return "\n".join(texts), tools, "; ".join(errors) or None


def shown(cid, answer, trace):
    """One case for --show: its answer, then its tool calls."""
    calls = "".join(f"\n  tool {t}" for t in trace)
    return f"\n--- {cid}\n{answer.strip() or '(empty)'}{calls}"


def score(case, answer, error):
    """Return (passed, detail)."""
    if error:
        return False, f"error: {error}"
    if not answer.strip():
        return False, "empty answer"
    if case["expect_unknown"]:
        return (True, "says it doesn't know") if says_unknown(answer) else (False, "should say it doesn't know")
    missing = [s for s in case["expect_sources"] if not cited(s, answer)]
    return (False, "missing " + ", ".join(missing)) if missing else (True, "all sources cited")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--golden", type=Path, default=GOLDEN)
    p.add_argument("--agent", default="contoso-assistant")
    p.add_argument("--opencode", default="opencode", help="OpenCode binary (default: on PATH)")
    p.add_argument("--min", type=int, default=8, help="minimum passing cases (default 8)")
    p.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    p.add_argument("--timeout", type=int, default=300, help="seconds per case (default 300)")
    p.add_argument("--show", action="store_true", help="print each answer after the table")
    p.add_argument("--judge", action="store_true", help="also require a pass from the LLM judge (lab proxy up)")
    p.add_argument("--judge-url", help="OpenAI-compatible base URL of lab proxy (default: evals/judge)")
    a = p.parse_args(argv)

    try:
        cases = load(a.golden)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.only:
        unknown = set(a.only) - {c["id"] for c in cases}
        if unknown:
            print(f"error: unknown case ids: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c["id"] in a.only]

    judge = load_judge()
    judge_url = judge.start(a.judge, a.judge_url or judge.URL)
    rows, answers = [], []
    with tempfile.TemporaryDirectory() as cwd:  # outside the repo: its CLAUDE.md/AGENTS.md stay out of the prompt
        for c in cases:
            print(f"… {c['id']}", file=sys.stderr, flush=True)
            answer, tools, error = ask(a.opencode, a.agent, c["question"], a.timeout, cwd, trace := [])
            ok, detail = score(c, answer, error)
            col = ()
            if judge_url:
                ok, verdict, detail = judge.apply(ok, detail, c["question"], c["reference"], answer, judge_url)
                col = (verdict,)
            rows.append((c["id"], c["lang"], "PASS" if ok else "FAIL", str(len(tools)), *col, detail))
            answers.append((c["id"], answer, trace))

    head = ("case", "lang", "result", "tools", *(("judge",) if judge_url else ()), "detail")
    widths = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head) - 1)]
    for r in [head, *rows]:
        print("  ".join(r[i].ljust(w) for i, w in enumerate(widths)) + "  " + r[-1])
    passed = sum(r[2] == "PASS" for r in rows)
    print(f"\nscore: {passed}/{len(rows)} (min {a.min})")
    if a.show:
        for case in answers:
            print(shown(*case))
    return 0 if passed >= a.min else 1


if __name__ == "__main__":
    sys.exit(main())
