#!/usr/bin/env python3
"""Repo rules that review keeps missing. Run by scripts/check.sh; exits 1 on any finding.

  code_rules.py [file ...]   check these files (default: tracked and new untracked files)

1. No issue references (a hash and an issue number, or an acceptance-criterion label: AC plus a
   number) in code, comments, configs, docs and check names. Say what a line does, not which
   ticket asked for it: tickets close, the code stays. Issue numbers go in commits and PRs.
2. smoke.py proves outcomes (a request works, a denial holds), never reads desired state back:
   no image tags, resources, securityContext, chart pins, NetworkPolicy or Flux specs, Flux
   annotations. Git, scripts/policy.py and Flux already cover those (k8s-component skill).
3. A smoke.py holds at most MAX_CHECKS checks (s.check, s.denial, s.internet, s.ok): past that,
   cut before adding.
4. A smoke.py that spends a caller's model budget ("spend N tokens" to the e2e mock) does it as a
   fake caller of its own, declared as BUDGET_USER = "<name>": no two components claim one name and
   no other smoke.py names it, so no smoke finds its caller's budget spent by another.
5. A SKILL.md has a name and a description of at most MAX_DESCRIPTION characters (every session
   loads it) and a body of at most MAX_BODY lines (loaded when the skill triggers).
6. An action in .github/ is pinned like an image: `uses: owner/repo@<40-hex commit> # <tag>`. A tag
   can be moved to other code. Actions of this repo (`./.github/…`, checked too) need no pin.
7. Secret PIN_TOKEN (it acts as the owner) is read only by a job with `environment: pin`,
   the environment meant for `main` alone. Another job names each secret it reads, and passes none on with `secrets: inherit`.
A smoke line that reads such a field as an outcome (a value the smoke itself made the cluster
produce: an admitted dry-run pod's defaults, a field Flux must revert) ends with
`# lint-ok: <why it is an outcome>`.
"""
import pathlib, re, subprocess, sys

import yaml

ISSUE_REF = re.compile(r"(?<![\w&$/{])#\d{1,4}\b|\bAC\d+\b")
# Vendored upstream files, and the ADRs (history is their job).
SKIP = re.compile(r"^(docs/adr/|platform/([^/]+/)?(agentgateway-crds/manifests/gateway-api-v|flux/manifests/gotk-components))")
# What a smoke.py must not read back from the cluster: (pattern, what it is).
CONFIG_READS = [
    (re.compile(r"\]\.image\b|\.containers\[[^]]*\]\.image|\{\.image\}"), "a container image (Git pins it)"),
    (re.compile(r"\.resources\.(requests|limits)\b|\[\"resources\"\]|\.get\(\"resources\""), "resources (policy.py checks them)"),
    (re.compile(r"\.securityContext\.|\[\"securityContext\"\]"), "a securityContext field (policy.py and Pod Security check them)"),
    (re.compile(r"\bCHART_VERSION\b|\bchartVersion\b|\"list\", *\"--filter\""), "a chart pin (Flux applies it)"),
    (re.compile(r"[\"']networkpolic(y|ies)[\"']"), "a NetworkPolicy (probe the traffic instead)"),
    (re.compile(r"healthCheck(s|Exprs)"), "a Flux Kustomization's health checks (flux_check.py checks them)"),
    (re.compile(r"kustomize\\?\.toolkit\\?\.fluxcd\\?\.io/(prune|force)"), "a Flux annotation (flux_check.py checks it)"),
    (re.compile(r"pod-security\\?\.kubernetes\\?\.io/"), "Pod Security labels (admit or reject a pod instead)"),
]
SMOKE = re.compile(r"^(infra|platform|tenants)/([^/]+/){1,3}smoke\.py$")
LINT_OK = re.compile(r"#\s*lint-ok:\s*\S")
OK_CHECK = re.compile(r"\bs\.(check|denial|internet|ok)\(")
MAX_CHECKS = 60
CLAIM = re.compile(r'^BUDGET_USER = "([^"]+)"', re.M)
SPENDS = re.compile(r"\bspend (\d+|\{[^}]*\}) tokens\b")
SKILL = re.compile(r"(^|/)SKILL\.md$")
FRONT_MATTER = re.compile(r"\A---\n(.*?\n)---[ \t]*(?:\n|\Z)(.*)\Z", re.S)
# A `uses` key, plain, quoted or in a flow mapping, and the one spelling of the line that passes.
ACTION_FILE = re.compile(r"^\.github/.+\.ya?ml$")
USES = re.compile(r"""^(?!\s*#).*?(?:^|[\s{,])(?:["']uses["']\s*:|uses\s*:(?:\s|$))""")
PINNED = re.compile(r"\s*(?:- )?uses: (?:\./\.github/\S+|[\w.-]+/[\w./-]+@[0-9a-f]{40} # v?\d\S*)\s*")
# In an expression, any use of `secrets` but one other secret by its plain name: PIN_TOKEN, all of them, a computed name.
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.S)
PIN_TOKEN = re.compile(r"\bsecrets\b(?!\.(?!PIN_TOKEN\b)[\w-]+|\['(?!PIN_TOKEN')[\w-]+'\])", re.I)
MAX_DESCRIPTION = 400
MAX_BODY = 150


def budget_findings(smokes):
    """Rule 4 over {smoke.py path: text}. It can't see whose token a spending call carries: review that."""
    out, owner = [], {}
    for f, text in sorted(smokes.items()):
        claims = CLAIM.findall(text)
        if SPENDS.search(text) and not claims:
            out.append(f'{f}: spends model budget without a caller of its own: declare BUDGET_USER = "<name>"')
        for user in claims:
            if user in owner:
                out.append(f"{f}: BUDGET_USER {user} is already claimed by {owner[user]}")
            owner.setdefault(user, f)
    for user, f in owner.items():
        for other, text in sorted(smokes.items()):
            if other != f and user not in CLAIM.findall(text) and re.search(rf"[\"']{re.escape(user)}[\"']", text):
                out.append(f"{other}: uses {user}, whose model budget {f} spends")
    return out


def skill_findings(f, text):
    """Rule 5 over one SKILL.md."""
    m = FRONT_MATTER.match(text)
    try:
        meta = yaml.safe_load(m.group(1)) if m else None
    except yaml.YAMLError as e:
        return [f"{f}: front matter is not valid YAML ({getattr(e, 'problem', None) or e}): quote a value with ': ' in it"]
    if not isinstance(meta, dict):
        return [f"{f}: no YAML front matter with name and description"]
    out = [f"{f}: no {key} in the front matter" for key in ("name", "description")
           if not isinstance(meta.get(key), str) or not meta[key].strip()]
    if len(str(meta.get("description") or "")) > MAX_DESCRIPTION:
        out.append(f"{f}: description of {len(str(meta['description']))} characters (max {MAX_DESCRIPTION}): say what it does and when to use it")
    body = len(m.group(2).splitlines())
    if body > MAX_BODY:
        out.append(f"{f}: body of {body} lines (max {MAX_BODY}): cut it, or move reference text to a file beside it")
    return out


def pin_token_findings(f, text):
    """Rule 7 over one file in .github/: the parts of it outside a job with `environment: pin`."""
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return [f"{f}: not valid YAML: {e}"]
    doc = doc if isinstance(doc, dict) else {}
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    parts = {"outside its jobs": {k: v for k, v in doc.items() if k != "jobs"}}
    for name, job in jobs.items():
        env = job.get("environment") if isinstance(job, dict) else None
        if (env.get("name") if isinstance(env, dict) else env) != "pin":
            parts[f"in job {name}"] = job
    return [f"{f}: can read Secret PIN_TOKEN {where} without `environment: pin`" for where, part in parts.items()
            if isinstance(part, dict) and part.get("secrets") == "inherit"
            or any(PIN_TOKEN.search(e) for v in strings(part) for e in EXPRESSION.findall(v))]


def strings(node):
    """Every string value in parsed YAML."""
    if isinstance(node, str):
        yield node
    for v in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
        yield from strings(v)


def tracked():
    """Tracked files plus new ones not yet added, so a local run sees what CI will."""
    git = lambda *a: subprocess.run(["git", "ls-files", *a], capture_output=True, text=True, check=True).stdout.split()
    return sorted(set(git() + git("--others", "--exclude-standard")))


def main(paths):
    findings, smokes = [], {}
    for f in paths:
        if SKIP.match(f):
            continue
        try:
            text = pathlib.Path(f).read_text()
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        if SKILL.search(f):
            findings += skill_findings(f, text)
        if ACTION_FILE.match(f):
            findings += pin_token_findings(f, text)
        smoke = bool(SMOKE.match(f))
        checks = 0
        if smoke:
            smokes[f] = text
        for n, line in enumerate(text.splitlines(), 1):
            m = ISSUE_REF.search(line)
            if m:
                findings.append(f"{f}:{n}: issue reference '{m.group(0)}': say what it does, not which ticket")
            if ACTION_FILE.match(f) and USES.match(line) and not PINNED.fullmatch(line):
                findings.append(f"{f}:{n}: action not pinned: write `uses: owner/repo@<commit SHA> # <tag>`")
            if not smoke:
                continue
            checks += len(OK_CHECK.findall(line))
            for rx, what in CONFIG_READS:
                if rx.search(line) and not LINT_OK.search(line):
                    findings.append(f"{f}:{n}: smoke.py reads back {what}: check an outcome instead")
        if smoke and checks > MAX_CHECKS:
            findings.append(f"{f}: {checks} checks (max {MAX_CHECKS}): delete config or duplicate checks before adding")
    findings += budget_findings(smokes)
    print("\n".join(findings) if findings else f"code rules: {len(paths)} files clean")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or tracked()))
