#!/usr/bin/env python3
"""A PR that changes what goes into a component's image must bump the image tag in its manifest.

The image workflows never overwrite a pushed tag, so code under a component's `app/` (tests
excluded; plus what its Dockerfile copies from elsewhere, see EXTRA) that ships with the old tag reaches no cluster.
Reads the PR files API as one JSON object per line (`gh api .../files --paginate --jq '.[]'`);
prints one line per component whose code changed and whose tag didn't, and exits 1 then.
"""
import json
import re
import sys

# Copied into the image besides app/ (their Dockerfiles' COPY lines).
EXTRA = {"contoso-hr": ("tenants/contoso/systems/fake-contoso/hr/",),
         "hub-portal": ("platform/catalog/mcp.py", "platform/catalog/hosted.py", "platform/catalog/workflows.py",
                        "platform/catalog/chat_prompt.py")}
COMPONENT = r"(?:platform|tenants/[a-z0-9-]+)/(?:[a-z0-9-]+/)??([a-z0-9-]+)"  # flat, or in a slice (ADR 0049)
SHIPS = re.compile(rf"^{COMPONENT}/app/(?!(?:.*/)?(?:test_[^/]*\.py|__pycache__/))")


def tag_of(line, component):
    m = re.search(rf"ghcr\.io/xmunozdev/{re.escape(component)}:([^@\s\"']+)", line)
    return m[1] if m else None


def unbumped(files):
    """Components whose shipped files changed in `files` without a changed tag in their manifest."""
    code, patches = set(), {}  # image names; image name -> its manifest's patch
    for f in files:
        name = f["filename"]
        if m := SHIPS.match(name):
            code.add(m[1])
        for c, prefixes in EXTRA.items():
            if name.startswith(prefixes):
                code.add(c)
        if m := re.fullmatch(rf"{COMPONENT}/manifests/\1\.yaml", name):
            patches[m[1]] = f.get("patch")
    out = []
    for c in sorted(code):
        patch = patches.get(c)
        if patch is None and c in patches:
            continue  # GitHub left the patch out (a huge diff): can't tell, don't block
        old = {tag_of(l[1:], c) for l in (patch or "").splitlines() if l.startswith("-")} - {None}
        new = {tag_of(l[1:], c) for l in (patch or "").splitlines() if l.startswith("+")} - {None}
        if not new or new <= old:
            out.append(c)
    return out


if __name__ == "__main__":
    bad = unbumped([json.loads(l) for l in sys.stdin if l.strip()])
    for c in bad:
        print(f"{c}: its image code changed but the tag in its manifests/{c}.yaml didn't; "
              "bump the tag (and drop the digest), or the new code never ships")
    sys.exit(1 if bad else 0)
