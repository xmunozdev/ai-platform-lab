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
A smoke line that reads such a field as an outcome (a value the smoke itself made the cluster
produce: an admitted dry-run pod's defaults, a field Flux must revert) ends with
`# lint-ok: <why it is an outcome>`.
"""
import pathlib, re, subprocess, sys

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


def tracked():
    """Tracked files plus new ones not yet added, so a local run sees what CI will."""
    git = lambda *a: subprocess.run(["git", "ls-files", *a], capture_output=True, text=True, check=True).stdout.split()
    return sorted(set(git() + git("--others", "--exclude-standard")))


def main(paths):
    findings = []
    for f in paths:
        if SKIP.match(f):
            continue
        try:
            text = pathlib.Path(f).read_text()
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        smoke = bool(SMOKE.match(f))
        checks = 0
        for n, line in enumerate(text.splitlines(), 1):
            m = ISSUE_REF.search(line)
            if m:
                findings.append(f"{f}:{n}: issue reference '{m.group(0)}': say what it does, not which ticket")
            if not smoke:
                continue
            checks += len(OK_CHECK.findall(line))
            for rx, what in CONFIG_READS:
                if rx.search(line) and not LINT_OK.search(line):
                    findings.append(f"{f}:{n}: smoke.py reads back {what}: check an outcome instead")
        if smoke and checks > MAX_CHECKS:
            findings.append(f"{f}: {checks} checks (max {MAX_CHECKS}): delete config or duplicate checks before adding")
    print("\n".join(findings) if findings else f"code rules: {len(paths)} files clean")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or tracked()))
