# ADR 0036: The audit trail is the gateway's access log

**Status:** Accepted · 2026-12-15 (builds on ADR 0014)

**Context:** traces show one request's path, not "what did agent X do as user Y" over weeks.
Every model and tool call already passes lab-gateway; the VM has no room for a log store.

**Decision:** one access-log record per lab-gateway call, exported over OTLP to the collector
and on to Grafana Cloud Logs: time, user `sub`, agent `azp`, model alias or MCP tool,
`allow`/`deny`, HTTP status, trace ID. Metadata only, as ADR 0014: no prompt, completion,
tool argument, result, error text, username or email. A dashboard kept in Git reads it.
Rejected: an in-cluster Loki or Postgres (256–512 Mi the VM lacks) and audit records written
by each agent or MCP server (an agent that misbehaves also controls its own log).

**Consequences:** no new pod; the collector token needs `logs:write`. Retention is the Grafana
Cloud free tier (~14 days). Calls that bypass the gateway (in-cluster, gateway-less) leave no
record, so NetworkPolicies must keep the gateway the only path to models and tools.

**Enterprise:** APIM/AI gateway diagnostic logs to Log Analytics, with a retention the
compliance team sets (AI Act Art. 19: ≥ 6 months for high-risk systems).
