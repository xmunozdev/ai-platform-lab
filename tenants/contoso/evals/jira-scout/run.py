#!/usr/bin/env python3
"""Run the jira-scout golden set on the hosted agent (laptop, or CI under tenants/contoso/evals/ci_proxy.py). Stdlib only.

    python3 tenants/contoso/evals/jira-scout/run.py [--min 8] [--only ID ...] [--show] [--judge]

For each case in golden.jsonl it asks model `contoso-assistant` (the hosted agent, as OpenCode's
agent and the web chat do) through `lab proxy` at /v1/chat/completions; the answer's X-Agent-Tools
header names the tools the model asked for. It scores the answer: a case passes when every expected source is cited (Jira key or
Confluence page title), or, for `expect_unknown`, when the answer says it doesn't know.
With --judge, a case that passes also needs a `pass` from the LLM judge (tenants/contoso/evals/judge) against
the case's `reference`. Prints a table and the score; exits 1 when the score is below --min,
2 on bad input or no `lab proxy` session.
"""

import argparse
import importlib.util
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "golden.jsonl"
DASHES = str.maketrans({"–": "-", "—": "-", "‐": "-", "’": "'", "‘": "'"})
UNKNOWN = re.compile(r"\b(i\s+(?:don't|do\s+not)\s+know|no\s+lo\s+s[eé])\b")
KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
FIELDS = {"id", "question", "lang", "expect_sources", "expect_unknown", "reference"}
MODEL = "contoso-assistant"
TOOLS_HEADER = "X-Agent-Tools"  # platform/agent-runtime/hosted-agents: the tools the run called, in order
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # lab proxy is local: skip HTTP(S)_PROXY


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


def ask(url, question, timeout, trace=None, model=MODEL):
    """Return (answer text, tool names, error or None) for one chat completion at `url` (lab proxy or
    the CI proxy); `trace`, if a list, gets each tool name."""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": question}]}).encode()
    req = urllib.request.Request(f"{url}/chat/completions", body, {"Content-Type": "application/json"})
    try:
        with OPEN(req, timeout=timeout) as r:
            tools = [t for t in (r.headers.get(TOOLS_HEADER) or "").split(",") if t]
            answer = json.loads(r.read())["choices"][0]["message"]["content"] or ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read())["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = e.reason
        return "", [], f"HTTP {e.code}: {msg}"
    except (urllib.error.URLError, OSError) as e:
        return "", [], f"no proxy at {url}: {getattr(e, 'reason', e)}"
    except (ValueError, KeyError, IndexError, TypeError):
        return "", [], "not a chat completion"
    if trace is not None:
        trace.extend(tools)
    return answer, tools, None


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
    p.add_argument("--url", help="OpenAI-compatible base URL of lab proxy (default: tenants/contoso/evals/judge)")
    p.add_argument("--min", type=int, default=8, help="minimum passing cases (default 8)")
    p.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    p.add_argument("--timeout", type=int, default=300, help="seconds per case (default 300)")
    p.add_argument("--show", action="store_true", help="print each answer after the table")
    p.add_argument("--judge", action="store_true", help="also require a pass from the LLM judge (lab proxy up)")
    p.add_argument("--judge-url", help="OpenAI-compatible base URL of lab proxy (default: tenants/contoso/evals/judge)")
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
    for c in cases:
        print(f"… {c['id']}", file=sys.stderr, flush=True)
        answer, tools, error = ask(a.url or judge.URL, c["question"], a.timeout, trace := [])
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
