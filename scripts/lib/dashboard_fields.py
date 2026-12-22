#!/usr/bin/env python3
"""Every field a Grafana dashboard's LogQL queries is one lab-gateway's audit records carry.

  dashboard_fields.py [--policy tracing.yaml] [dashboard.json ...]

Emitted = the accessLog `add` names + the v1.8.1 default fields we read (DEFAULTS) - `remove`,
plus the stream labels Grafana Cloud derives from the OTLP resource (LABELS). Grafana Cloud Logs
stores attributes as structured metadata with dots turned into underscores. A renamed or removed
attribute would otherwise leave a dashboard silently empty. Exits 1 on any unknown field.
Parses label filters, `by`/`without` groupings and legends; parsers (`| json`, `| logfmt`),
`label_format`, `keep`/`drop` and `unwrap` are not checked, so the dashboards don't use them.
"""
import json, pathlib, re, sys
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
POLICY = ROOT / "platform/ai-gateway/agentgateway/manifests/tracing.yaml"
DASHBOARDS = sorted((ROOT / "platform/observability/observability/dashboards").glob("*.json"))
# v1.8.1 default access-log fields the dashboards may read (the mcp-gateway smoke reads them). Re-check
# them against the access-log docs when the agentgateway pin moves.
DEFAULTS = {"http.response.status_code", "agw.ai.original_model", "gen_ai.tool.name"}
# Stream labels and record fields Loki adds itself: service.name (lab-gateway) and the trace ID.
LABELS = {"service_name", "trace_id", "span_id", "detected_level"}
STRINGS = re.compile(r'"(?:[^"\\]|\\.)*"|`[^`]*`')
FIELD = re.compile(r"(?:^|[|{,(]|\band\b|\bor\b)\s*([A-Za-z_]\w*)\s*(?:=~|!~|!=|>=|<=|==|=|>|<)")
GROUPING = re.compile(r"\b(?:by|without)\s*\(([^)]*)\)")


def emitted(policy):
    for doc in yaml.safe_load_all(policy.read_text()):
        attrs = (((doc or {}).get("spec", {}).get("frontend", {}).get("accessLog") or {}).get("otlp") or {}).get("attributes")
        if attrs is not None:
            names = {a["name"] for a in attrs.get("add", [])} | (DEFAULTS - set(attrs.get("remove", [])))
            return {n.replace(".", "_") for n in names} | LABELS
    sys.exit(f"{policy}: no accessLog.otlp.attributes")


def fields(logql):
    """Field names a LogQL query filters or groups on (string literals and ranges ignored)."""
    q = re.sub(r"\[[^]]*\]", "", STRINGS.sub('""', logql))
    found = set(FIELD.findall(q))
    for group in GROUPING.findall(q):
        found |= {f.strip() for f in group.split(",") if f.strip()}
    return found


def queries(node):
    """(where, LogQL) for every panel target and query variable in a dashboard."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "expr" and isinstance(v, str):
                yield node.get("refId", "?"), v
            elif k == "legendFormat" and isinstance(v, str):
                yield "legend", " ".join(f'| {f}=""' for f in re.findall(r"\{\{\s*(\w+)\s*\}\}", v))
            elif k == "query" and isinstance(v, str) and node.get("type") == "query":
                yield f"${node.get('name', '?')}", v
            else:
                yield from queries(v)
    elif isinstance(node, list):
        for v in node:
            yield from queries(v)


def main(argv):
    policy, files = POLICY, DASHBOARDS
    if argv[:1] == ["--policy"]:
        policy, argv = pathlib.Path(argv[1]), argv[2:]
    files = [pathlib.Path(f) for f in argv] or files
    known, bad = emitted(policy), 0
    for f in files:
        before = bad
        dash = json.loads(f.read_text())
        found = [(p.get("title", "?"), w, q) for p in dash.get("panels", []) for w, q in queries(p.get("targets", []))]
        found += [("variables", w, q) for w, q in queries(dash.get("templating", {}))]
        for title, where, q in found:
            for field in sorted(fields(q) - known):
                bad += 1
                print(f"{f.name}: {title} ({where}) queries `{field}`, which the access log ({policy.name}) does not emit")
        if bad == before:
            print(f"{f.name}: {len(found)} queries, every field emitted")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
