#!/usr/bin/env python3
"""Score how well model `contoso` picks the agent that answers (ADR 0051), as the person signed in. Stdlib only.

    python3 tenants/contoso/evals/router/run.py [--min N] [--only ID ...] [--show]   # lab login --user marta | ana; lab proxy

Runs the golden cases of that person. Someone with several agents (marta): the router's own code and prompt, from this
checkout, ask alias `fast` through `lab proxy` and no agent runs, so the seconds and tokens are what the choice adds to
an answer. Someone with one agent (ana): the deployed `contoso` is asked and its answer says who gave it; the router
asks no model there. An agent outside the person's groups is a LEAK. Exits 1 on any leak or a score below --min
(default: 80%), 2 on bad input or no session.
"""
import argparse
import importlib.util
import json
import math
import os
import sys
import time
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
RUNTIME = REPO / "platform/agent-runtime/hosted-agents/manifests"  # slice-ok: the set scores the code and prompt that run there
FIELDS = {"id", "person", "lang", "expect", "question", "history"}
GROUPS = {"marta": ["developer", "employee"], "ana": ["employee", "hr"]}  # as in the realm
ASKS = "question"  # what `expect` and a pick say when the router asks the person something
URL = "http://127.0.0.1:8089"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


os.environ.update(AGENT_NAME="contoso", AGENT_MODEL="fast")
router = load_module("router", RUNTIME / "router.py")
scout = load_module("scout_run", HERE.parent / "jira-scout/run.py")  # ask() and OPEN: the call through lab proxy
lab = load_module("ci_proxy", HERE.parent / "ci_proxy.py").lab  # the `lab login` session file


def load(path):
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for c in cases:
        if set(c) != FIELDS:
            raise ValueError(f"case {c.get('id', '?')}: needs exactly {sorted(FIELDS)}")
    return cases


def allowed(person, routes):
    """{agent: its `when`} of the agents the person's groups may call."""
    return {n: r["when"] for n, r in routes.items() if set(GROUPS[person]) & set(r["groups"])}


def conversation(case):
    out = []
    for question, by, answer in case["history"]:
        out += [{"role": "user", "content": question}, {"role": "assistant", "content": f"*Answered by {by}*\n\n{answer}"}]
    return [*out, {"role": "user", "content": case["question"]}]


def pick(case, prompt, mine, url, timeout):
    """(the agent picked or ASKS, seconds, tokens, the router's question, error) of one routing call."""
    def post(to, data, headers, _):  # lab proxy adds the signed-in user's token
        try:
            with scout.OPEN(scout.urllib.request.Request(to, data, {"Content-Type": "application/json"}), timeout=timeout) as r:
                return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, ""
        except OSError as e:
            raise router.Upstream(f"no proxy at {url}: {getattr(e, 'reason', e)}") from None
    router.agent.GATEWAY = url
    began = time.monotonic()
    try:
        name, question, usage = router.choose("", prompt, router.turns(conversation(case)), mine, post)
    except (router.Upstream, ValueError, KeyError, IndexError, TypeError) as e:
        return "", 0.0, 0, "", str(e) or e.__class__.__name__
    return name or ASKS, time.monotonic() - began, int(usage.get("total_tokens") or 0), question, None


def answered_by(case, url, timeout):
    """(the agent the deployed router's answer names, or ASKS, its text, error)."""
    text, _, error = scout.ask(f"{url}/v1", case["question"], timeout, model="contoso")
    mark = router.MARK.match(text)
    return (mark[1] if mark else ASKS), text, error


def score(case, got, mine, error):
    """(PASS, FAIL, LEAK or ERROR, detail)."""
    if error:
        return "ERROR", error
    if got != ASKS and got not in mine:
        return "LEAK", f"{got}: {case['person']} may not call it"
    return ("PASS", got) if got == case["expect"] else ("FAIL", f"{got}, want {case['expect']}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--golden", type=Path, default=HERE / "golden.jsonl")
    p.add_argument("--url", default=URL, help=f"lab proxy (default {URL})")
    p.add_argument("--min", type=int, help="minimum passing cases (default 80%%); a leak always fails")
    p.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    p.add_argument("--timeout", type=int, default=120, help="seconds per call (default 120)")
    p.add_argument("--pause", type=float, default=5, help="seconds between calls: `fast` allows 8K tokens a minute (default 5)")
    p.add_argument("--show", action="store_true", help="print the router's questions and the deployed router's answers")
    a = p.parse_args(argv)

    person = (lab.load_tokens() or {}).get("user")
    if person not in GROUPS:
        print(f"error: signed in as {person or 'nobody'}: run `lab login --user {'` or `--user '.join(GROUPS)}`, and `lab proxy`", file=sys.stderr)
        return 2
    try:
        cases = [c for c in load(a.golden) if c["person"] == person]
        prompt, routes = router.load_catalog(RUNTIME / "contoso.json")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    unknown = set(a.only or []) - {c["id"] for c in cases}
    if unknown:
        print(f"error: unknown case ids for {person}: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    cases = [c for c in cases if not a.only or c["id"] in a.only]

    mine, rows, texts, cost = allowed(person, routes), [], [], []
    for i, c in enumerate(cases):
        print(f"… {c['id']}", file=sys.stderr, flush=True)
        time.sleep(a.pause if i else 0)
        if len(mine) > 1:
            got, seconds, tokens, text, error = pick(c, prompt, mine, a.url, a.timeout)
            if not error:
                cost.append((seconds, tokens))
            spent = (f"{seconds:.1f}", str(tokens))
        else:
            (got, text, error), spent = answered_by(c, a.url, a.timeout), ("-", "-")
        result, detail = score(c, got, mine, error)
        rows.append((c["id"], c["lang"], result, *spent, detail))
        texts.append((c["id"], text))

    head = ("case", "lang", "result", "seconds", "tokens", "picked")
    widths = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head) - 1)]
    for r in [head, *rows]:
        print("  ".join(r[i].ljust(w) for i, w in enumerate(widths)) + "  " + r[-1])
    count = lambda what: sum(r[2] == what for r in rows)
    least = math.ceil(len(rows) * 0.8) if a.min is None else a.min
    print(f"\nscore: {count('PASS')}/{len(rows)} (min {least}) as {person}, leaks: {count('LEAK')}, errors: {count('ERROR')}")
    if cost:
        print(f"the choice adds, per question: {sum(s for s, _ in cost) / len(cost):.1f} s and {round(sum(t for _, t in cost) / len(cost))} tokens"
              f" (slowest {max(s for s, _ in cost):.1f} s)")
    for cid, text in texts if a.show else []:
        if text:
            print(f"\n--- {cid}\n{text.strip()}")
    return 0 if count("PASS") >= least and not count("LEAK") else 1


if __name__ == "__main__":
    sys.exit(main())
