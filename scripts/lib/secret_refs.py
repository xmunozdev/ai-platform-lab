#!/usr/bin/env python3
"""Every Secret the VM's manifests read is one deploy/owner_secrets.py creates, or one the cluster makes itself.

Usage: secret_refs.py <render-dir> (one `<component with / as __>.yaml` per component, written by check.sh).
Prints one `error:` line per unknown "<namespace>/<Secret>[/<key>]" and exits 1.
"""
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "deploy"))
from owner_secrets import places  # noqa: E402


def refs(o):
    """(Secret, key or None) of each reference in an object."""
    if isinstance(o, dict):
        for field in ("secretKeyRef", "secretRef"):
            if isinstance(o.get(field), dict) and o[field].get("name"):
                yield o[field]["name"], o[field].get("key")
        if isinstance(o.get("secret"), dict) and (name := o["secret"].get("secretName") or o["secret"].get("name")):  # a volume, a projected one
            yield name, None
        for pull in o.get("imagePullSecrets") or []:
            yield pull["name"], None
        if isinstance(o.get("apiKeySecret"), str):  # kagent's ModelConfig
            yield o["apiKeySecret"], o.get("apiKeySecretKey")
        o = list(o.values())
    if isinstance(o, list):
        for v in o:
            yield from refs(v)


def unknown(docs, known):
    """docs: every rendered object; known: "<namespace>/<Secret>/<key>" ones. The unknown references, sorted."""
    names = {p.rsplit("/", 1)[0] for p in known}
    made = {f"{d['metadata'].get('namespace')}/{d['metadata']['name']}" for d in docs if d["kind"] == "Secret"}
    made |= {f"{d['metadata'].get('namespace')}/{d['spec']['secretName']}" for d in docs if d["kind"] == "Certificate"}
    out = set()
    for d in docs:
        if d["kind"] == "CustomResourceDefinition":
            continue
        for name, key in refs(d):
            where = f"{d['metadata'].get('namespace')}/{name}"
            if where in made or (where in names if key is None else f"{where}/{key}" in known):
                continue
            out.add(where + (f"/{key}" if key else ""))
    return sorted(out)


def main():
    docs = [d for f in sorted(pathlib.Path(sys.argv[1]).glob("*.yaml")) for d in yaml.safe_load_all(f.read_text()) if d]
    bad = unknown(docs, set(places()))
    for ref in bad:
        print(f"error: {ref}: add it to deploy/owner_secrets.py, or a new install lacks it")
    if not docs or bad:
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
