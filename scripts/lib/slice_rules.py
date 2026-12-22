#!/usr/bin/env python3
"""A slice reads another slice only through contracts (ADR 0049). Run by scripts/check.sh; exits 1 on any finding.

  slice_rules.py [file ...]   check these files (default: tracked and new untracked files)

A slice is `platform/<slice>/` or `tenants/<tenant>/`. A finding is a line of code or config that names a path inside
another slice: in full (`platform/identity/kc/x.json`, `$ROOT/platform/…`), relative (`../../identity/…`) or joined
(os.path.join, pathlib's `/`). Comments, docstrings and a bare component name (`platform/identity/kc`) are no reads.
The contracts, which any slice may use:
  - `deps` files, the YAML of a component's `flux/` folder, and READMEs;
  - `platform/catalog/`: it reads tenants and writes into other slices, and others may run its generators;
  - a file those generators write whole (its header says so).
Any other crossing says `# slice-ok: <why>` at the end of its line or alone on the line above, or its file is in
EXEMPT with the reason. Not seen: a path built from variables only (a glob over `{top}/**`, `HERE.parents[1] / …`).
"""
import ast, io, os, pathlib, re, subprocess, sys, tokenize

SLICE = re.compile(r"^(platform|tenants)/([^/]+)/")
HOME = r"(?:platform/[^/]+|tenants/[^/]+/(?:systems|tools|agents))/[^/]+"
BARE = re.compile(r"^(?:platform/[^/]+|tenants/[^/]+/(?:systems|tools|agents))/[^/.*]+/?$")
CONTRACT_READER = re.compile(rf"^platform/catalog/|/deps$|/README\.md$|^{HOME}/flux/.*\.yaml$")
# A path starts a word or follows a variable: `/namespaces/platform/…` and URLs are none.
PATH = re.compile(r"""(?:(?<![\w./$})-])|(?:\$\w*|[})])["']?/)(?:\./)?((?:\.\./)+|(?:platform|tenants)/)([\w.@{}$*<>/-]*)""")
OK = re.compile(r"slice-ok:\s*\S")
GENERATED = re.compile(r"\A(?:#[^\n]*\n)?# (?:GENERATED|Generated) by platform/catalog/|\A\{\s*\"_generated\": \"by platform/catalog/")
EXEMPT = [  # (files, why)
    (re.compile(r"^platform/experience/hub-portal/app/"),
     "the portal's forms edit main through PRs: these are paths in the GitHub tree, not reads of the checkout"),
    (re.compile(r"^platform/experience/hub-portal/(smoke\.py|e2e/(repo-fixtures\.py|gh-[^/]*\.json))$"),
     "they serve this checkout as the fake GitHub tree the forms edit, and compare the PRs' files with it"),
]


def slice_of(path):
    m = SLICE.match(path)
    return m[0] if m else None


def rendered(node):
    """The text of a Python expression that builds a path; `$` stands for what only the run knows."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(rendered(v) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        return rendered(node.left) + ("/" if isinstance(node.op, ast.Div) else "") + rendered(node.right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not isinstance(node.func.value, ast.Constant):
        if node.func.attr == "joinpath":
            return "/".join(map(rendered, [node.func.value, *node.args]))
        if node.func.attr == "join":
            return "/".join(map(rendered, node.args))
    return "$"


def python_code(text):
    """[(first line, last line, text)] of the strings and path expressions, docstrings left out; {line: comment}."""
    out, todo = [], [ast.parse(text)]
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        got = rendered(node) if isinstance(node, ast.expr) else "$"
        if got != "$":
            out.append((node.lineno, node.end_lineno, got))
        if got == "$" or not isinstance(node, (ast.Constant, ast.JoinedStr)):
            todo += ast.iter_child_nodes(node)
    notes = {t.start[0]: (t.string, t.line.lstrip().startswith("#"))
             for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type == tokenize.COMMENT}
    return out, notes


def other_code(name, text):
    """The same for any other file, line by line."""
    ext = name.rsplit(".", 1)[-1]
    mark = (None if ext == "json" else r"//|/\*|^\s*\*" if ext in ("js", "css", "ts") else "<!--" if ext in ("html", "svg", "md")
            else r"(?<!\S)#")
    out, notes = [], {}
    for i, line in enumerate(text.splitlines(), 1):
        at = next((m.start() for m in re.finditer(mark, line) if line[:m.start()].count('"') % 2 == 0
                   and line[:m.start()].count("'") % 2 == 0), len(line)) if mark else len(line)
        out.append((i, i, line[:at]))
        if at < len(line):
            notes[i] = (line[at:], not line[:at].strip())
    return out, notes


def generated(root, path):
    f = root / path
    return f.is_file() and bool(GENERATED.search(f.read_text(errors="replace")[:600]))


def findings(root, names):
    out = []
    for name in names:
        own = slice_of(name)
        if not own or CONTRACT_READER.search(name) or any(r.search(name) for r, _ in EXEMPT) or generated(root, name):
            continue
        try:
            text = (root / name).read_text()
            code, notes = python_code(text) if name.endswith(".py") else other_code(name, text)
        except (UnicodeDecodeError, FileNotFoundError, SyntaxError):  # binary, deleted; check.sh compiles every .py
            continue
        seen = set()
        for first, last, piece in code:
            if any(OK.search(notes[i][0]) for i in range(first, last + 1) if i in notes) or (
                    first - 1 in notes and notes[first - 1][1] and OK.search(notes[first - 1][0])):
                continue
            for m in PATH.finditer(piece):
                up = m[1].startswith("..")
                t = os.path.normpath(os.path.join(os.path.dirname(name), m[1] + m[2]) if up else m[1] + m[2])
                other = slice_of(t + "/")
                if (not other or other in (own, "platform/catalog/", t + "/") or (not up and BARE.match(t))
                        or t.endswith("/README.md") or generated(root, t) or (first, t) in seen):
                    continue
                seen.add((first, t))
                out.append(f"{name}:{first}: reads {t}, in another slice; use a contract (deps, catalog output, labels, Flux) "
                           "or say why with `# slice-ok: <why>`")
    return out


if __name__ == "__main__":
    root = pathlib.Path.cwd()
    names = sys.argv[1:] or subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True,
                                           check=True).stdout.splitlines()
    bad = findings(root, names)
    print("\n".join(bad))
    sys.exit(1 if bad else 0)
