#!/usr/bin/env python3
"""Every field a Grafana dashboard's LogQL queries is one lab-gateway's audit records carry, and every
pod metric and label its PromQL names is one the collector's kubeletstats receiver sends.

  dashboard_fields.py [--policy tracing.yaml] [--collector values.yaml] [dashboard.json ...]

Emitted = the accessLog `add` names + the v1.8.1 default fields we read (DEFAULTS) - `remove`,
plus the stream labels Grafana Cloud derives from the OTLP resource (LABELS). Grafana Cloud Logs
stores attributes as structured metadata with dots turned into underscores. A renamed or removed
attribute would otherwise leave a dashboard silently empty. Exits 1 on any unknown field.
Parses label filters, `by`/`without` groupings and legends; parsers (`| json`, `| logfmt`),
`label_format`, `keep`/`drop` and `unwrap` are not checked, so the dashboards don't use them.

In PromQL, only names that start with container_ or k8s_ are checked. Grafana Cloud turns dots into
underscores, adds the unit (SUFFIX) and makes the k8s.* resource attributes labels.
"""
import json, pathlib, re, sys
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
POLICY = ROOT / "platform/ai-gateway/agentgateway/manifests/tracing.yaml"
COLLECTOR = ROOT / "platform/observability/observability/values.yaml"
DASHBOARDS = sorted((ROOT / "platform/observability/observability/dashboards").glob("*.json"))
# v1.8.1 default access-log fields the dashboards may read (the mcp-gateway smoke reads them). Re-check
# them against the access-log docs when the agentgateway pin moves.
DEFAULTS = {"http.response.status_code", "agw.ai.original_model", "gen_ai.tool.name"}
# Stream labels and record fields Loki adds itself: service.name (lab-gateway) and the trace ID.
LABELS = {"service_name", "trace_id", "span_id", "detected_level"}
# Ending of a kubeletstats metric's Prometheus name, by the metric's unit: bytes, a ratio, cores (none).
SUFFIX = {"container.memory.": "_bytes", "k8s.container.": "_ratio", "container.cpu.usage": ""}
POD_NAME = re.compile(r"\b(?:container|k8s)_\w+")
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


def pod_metrics(values):
    """Prometheus names of what kubeletstats is told to send: metrics and resource attributes `enabled: true`."""
    r = yaml.safe_load(values.read_text())["config"]["receivers"]["kubeletstats"]
    on = lambda key: [k for k, v in r[key].items() if v["enabled"]]
    unknown = [m for m in on("metrics") if not m.startswith(tuple(SUFFIX))]
    if unknown:
        sys.exit(f"{values}: add the Prometheus ending of {', '.join(unknown)} to SUFFIX (dashboard_fields.py)")
    suffix = lambda m: next(end for start, end in SUFFIX.items() if m.startswith(start))
    return {(m + suffix(m)).replace(".", "_") for m in on("metrics")} | {a.replace(".", "_") for a in on("resource_attributes")}


def fields(logql):
    """Field names a LogQL query filters or groups on (string literals and ranges ignored)."""
    q = re.sub(r"\[[^]]*\]", "", STRINGS.sub('""', logql))
    found = set(FIELD.findall(q))
    for group in GROUPING.findall(q):
        found |= {f.strip() for f in group.split(",") if f.strip()}
    return found


def is_promql(target):
    return (target.get("datasource") or {}).get("type") == "prometheus"


def queries(node):
    """(where, LogQL) for every panel target and query variable in a dashboard."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "expr" and isinstance(v, str):
                yield node.get("refId", "?"), v
            elif k == "legendFormat" and isinstance(v, str) and is_promql(node):
                yield "legend", v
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
    policy, collector = POLICY, COLLECTOR
    while argv[:1] in (["--policy"], ["--collector"]):
        path = pathlib.Path(argv[1])
        policy, collector = (path, collector) if argv[0] == "--policy" else (policy, path)
        argv = argv[2:]
    files = [pathlib.Path(f) for f in argv] or DASHBOARDS
    logged, sent, bad = emitted(policy), pod_metrics(collector), 0
    for f in files:
        before, count = bad, 0
        dash = json.loads(f.read_text())
        targets = [(p.get("title", "?"), t) for p in dash.get("panels", []) for t in p.get("targets", [])]
        for title, node in targets + [("variables", dash.get("templating", {}))]:
            promql = is_promql(node)
            for where, q in queries(node):
                count += 1
                # Label names stand in strings too (label_replace), so PromQL keeps them.
                unknown = set(POD_NAME.findall(q)) - sent if promql else fields(q) - logged
                by = f"the collector ({collector.name}) does not send" if promql else f"the access log ({policy.name}) does not emit"
                for field in sorted(unknown):
                    bad += 1
                    print(f"{f.name}: {title} ({where}) queries `{field}`, which {by}")
        if bad == before:
            print(f"{f.name}: {count} queries, every field exists")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
