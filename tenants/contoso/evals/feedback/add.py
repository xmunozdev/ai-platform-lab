#!/usr/bin/env python3
"""Turn thumbs-down answers of the web chat into golden cases (laptop). Stdlib only.

    python3 tenants/contoso/evals/feedback/add.py [--file ratings.jsonl]

Reads the ratings from the VM (ssh to `ssh_target` in ~/.config/lab/config, which may ask for passwords), or from a file made
there with `ratings.py list --json`. Shows each one; the owner keeps it, with the sources and the right answer, or skips it.
A case holds what the owner saw in the preview and confirmed: never the user, the bad answer or the chat. This repository is
public. Only contoso-assistant's answers count: the set asks again, and the other agents and workflows can write.
"""

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
GOLDEN = HERE / "golden.jsonl"
FIXTURES = REPO / "tenants/contoso/systems/fake-contoso"
AGENT = "contoso-assistant"
FIELDS = {"id": str, "question": str, "lang": str, "expect_sources": list, "expect_unknown": bool, "reference": str}
REMOTE = ".lab-ratings.jsonl"  # in the owner's home on the VM, for the seconds between the two calls
LIST = "sudo k3s kubectl -n agents exec deploy/open-webui -- python3 /seed/ratings.py list --json"
SPANISH = re.compile(r"[¿¡áéíóúñ]|\b(el|la|los|qué|que|cómo|como|mis?|puedo|para)\b", re.I)


def lab():
    spec = importlib.util.spec_from_file_location("lab", REPO / "clients/lab/lab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fetch(target, run=subprocess.run):
    """The VM's ratings as text. Two calls: the first has a terminal, for sudo's password; the second is clean output."""
    run(["ssh", "-t", target, f"umask 077; {LIST} > {REMOTE}"], check=True)
    return run(["ssh", target, f"cat {REMOTE}; rm -f {REMOTE}"], check=True, stdout=subprocess.PIPE, text=True).stdout


def known_sources():
    """What an answer over the fake data can cite: Jira keys, Confluence titles, absence ids."""
    read = lambda name: json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    titles = {re.search(r"^title: (.+)$", p.read_text(encoding="utf-8"), re.M).group(1) for p in (FIXTURES / "pages").glob("*/*.md")}
    return {t["key"] for t in read("jira.json")} | {a["id"] for a in read("hr/absences.json")} | titles


def cases(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def problem(case, known):
    """Why a case can't be in the set, or ""."""
    if set(case) != set(FIELDS):
        return f"fields must be exactly {', '.join(FIELDS)}"
    wrong = [k for k, t in FIELDS.items() if not isinstance(case[k], t)]
    if wrong:
        return f"wrong type: {', '.join(wrong)}"
    if case["lang"] not in ("en", "es"):
        return "lang must be en or es"
    if not (case["id"] and case["question"].strip() and case["reference"].strip()):
        return "id, question and reference can't be empty"
    if case["expect_unknown"] == bool(case["expect_sources"]):
        return "either sources, or expect_unknown"
    if "@" in case["question"] + case["reference"]:
        return "an email address: this repository is public"
    bad = [s for s in case["expect_sources"] if not isinstance(s, str) or s not in known and not re.match(r"https://[^\s/]+", s)]
    return f"not a Jira key, Confluence title, absence id or https:// address: {bad[0]!r}" if bad else ""


def slug(question, taken):
    plain = unicodedata.normalize("NFKD", question).encode("ascii", "ignore").decode().lower()
    base = "-".join(re.findall(r"[a-z0-9]+", plain)[:6]) or "case"
    return next(s for s in (base, *(f"{base}-{n}" for n in range(2, len(taken) + 3))) if s not in taken)


def new_case(rating, taken, known, ask, say):
    """The case the owner writes for one rating, or None if they don't confirm it."""
    if rating["earlier"]:
        say(f"! Asked after {rating['earlier']} other question(s) in the chat. If it makes no sense alone, reword it.")
    question = ask("Question (Enter: as asked): ").strip() or " ".join(rating["question"].split())
    say("Sources a right answer cites, one a line (Jira key, page title, ABS-n, https://…). None: it should say it doesn't know.")
    sources = []
    while source := ask("  source (Enter: done): ").strip():
        if source in known or source.startswith("https://"):
            sources.append(source)
        else:
            say(f"  no such source in the fake data: {source}")
    reference = ""
    while not reference:
        reference = ask("The right answer: ").strip()
    case = {"id": slug(question, taken), "question": question, "lang": "es" if SPANISH.search(question) else "en",
            "expect_sources": sources, "expect_unknown": not sources, "reference": reference}
    if why := problem(case, known):
        say(f"Not written: {why}.")
        return None
    say("This goes in the public repository:\n" + json.dumps(case, ensure_ascii=False, indent=2))
    return case if ask("Write it? [y/N] ").strip().lower() == "y" else None


def review(ratings, golden, seen_file, ask=input, say=print):
    """Walks the owner through the ratings; returns how many cases it wrote."""
    known, seen = known_sources(), set(seen_file.read_text().split()) if seen_file.exists() else set()
    todo = [r for r in ratings if r["rating"] == "down" and r["id"] not in seen]
    mine = [r for r in todo if r["agent"] == AGENT and r["question"]]
    if len(todo) > len(mine):
        say(f"{len(todo) - len(mine)} left out: not an answer of {AGENT}, or without its text.")
    written = 0
    for n, r in enumerate(mine, 1):
        say(f"\n[{n}/{len(mine)}] {r['date']}\nquestion: {r['question']}\nanswer:   {r['answer']}")
        say("".join(f"{k}: {r[k]}\n" for k in ("reason", "comment") if r[k]).rstrip() or "(no comment)")
        choice = ""
        while choice not in ("k", "s", "l", "q"):
            choice = ask("[k]eep, [s]kip for good, [l]ater, [q]uit: ").strip().lower()[:1]
        if choice == "q":
            break
        if choice == "k":
            case = new_case(r, {c["id"] for c in cases(golden)}, known, ask, say)
            if not case:
                continue  # it comes up again next time
            with golden.open("a", encoding="utf-8") as f:
                f.write(json.dumps(case, ensure_ascii=False) + "\n")
            written += 1
        if choice in ("k", "s"):
            seen_file.parent.mkdir(parents=True, exist_ok=True)
            with seen_file.open("a") as f:
                f.write(r["id"] + "\n")
    say(f"\n{written} case(s) added" + (f" to {golden}. Run the set, then open a PR." if written else "."))
    return written


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--file", type=Path, help="ratings already fetched, instead of ssh")
    a = p.parse_args(argv)
    client = lab()
    try:
        if a.file:
            text = a.file.read_text(encoding="utf-8")
        elif target := client.ssh_target(client.read_config()):
            text = fetch(target)
        else:
            sys.exit("no ssh_target=<you>@<vm> in ~/.config/lab/config (or use --file)")
        ratings = [json.loads(line) for line in text.splitlines() if line.strip()]
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(f"can't read the ratings: {e}")
    try:
        review(ratings, GOLDEN, client.lab_dir() / "ratings-seen")
    except (EOFError, KeyboardInterrupt):
        print("\nstopped; the cases already confirmed are written")


if __name__ == "__main__":
    main()
