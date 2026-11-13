#!/usr/bin/env python3
"""crd_schemas.py <dir>: CRDs (multi-doc YAML on stdin) -> kubeconform JSON schemas in
<dir>/<group>/<kind>_<version>.json, the same layout as the datreeio CRDs-catalog.

check.sh tries these before the catalog, so resources are validated against the CRDs of the
pinned chart, not the catalog's `main` (which lagged agentgateway v1.7.0, #129). As strict as the
catalog: objects with properties and no additionalProperties get `additionalProperties: false`
(unless x-kubernetes-preserve-unknown-fields or a oneOf/anyOf/allOf/not branch), int-or-string
and nullable are expanded. Like the catalog, x-kubernetes-validations (CEL) rules aren't checked.
"""
import json
import pathlib
import sys

import yaml


COMBINATORS = ("oneOf", "anyOf", "allOf", "not")


def strict(s, branch=False):
    """branch: s is a oneOf/anyOf/allOf/not branch, which lists only some properties; closing it
    would reject valid resources (e.g. Gateway API address types), so it stays open."""
    if isinstance(s, list):
        return [strict(x, branch) for x in s]
    if not isinstance(s, dict):
        return s
    s = {k: strict(v, k in COMBINATORS) for k, v in s.items()}
    if s.pop("x-kubernetes-int-or-string", False):
        s.pop("type", None)
        s["oneOf"] = [{"type": "string"}, {"type": "integer"}]
    if s.pop("nullable", False) and isinstance(s.get("type"), str):
        s["type"] = [s["type"], "null"]
    if ("properties" in s and "additionalProperties" not in s and not branch
            and not s.get("x-kubernetes-preserve-unknown-fields")):
        s["additionalProperties"] = False
    return s


def main():
    out = pathlib.Path(sys.argv[1])
    n = 0
    for doc in yaml.safe_load_all(sys.stdin):
        if not isinstance(doc, dict) or doc.get("kind") != "CustomResourceDefinition":
            continue
        spec = doc["spec"]
        for v in spec.get("versions", []):
            schema = (v.get("schema") or {}).get("openAPIV3Schema")
            if not schema:
                continue
            f = out / spec["group"] / f"{spec['names']['kind'].lower()}_{v['name']}.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(strict(schema)))
            n += 1
    if n == 0:
        sys.exit("crd_schemas.py: no CRD schemas on stdin")
    print(f"{n} CRD schemas from the pinned charts")


if __name__ == "__main__":
    main()
