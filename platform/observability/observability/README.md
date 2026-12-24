# observability (OTel collector)

One OTLP endpoint (`otel-collector.observability.svc` :4317/:4318) exporting traces,
metrics and logs to Grafana Cloud (EU). Only the collector knows the vendor and has egress (like an
Azure Monitor agent). Metadata only, no prompt text (ADR 0014). Deps: `infra/k3s`, `agentgateway-crds`.

- Pipelines: otlp (+ prometheus scrape of `lab-gateway-metrics:15020`, 30 s) →
  `memory_limiter` → `batch` → `otlp_http/grafana`; logs (otlp only) are lab-gateway's audit
  records (ADR 0036).
- Pods' memory and CPU against their limits come from the kubelet every 30 s (`kubeletstats`, five metrics per
  container). Its ClusterRole reads `nodes/stats` and `nodes/pods`, nothing at the API server. The kubelet's
  `/pods` holds pods' environment (Secrets by name only); the receiver takes the limits and sends numbers.
- **Headroom dashboard** (`dashboards/headroom.json`, import it with the Prometheus data source): per container use now,
  7-day peak, limit; the sum of peaks against the VM's 8 GB. Limit = `usage` ÷ its share, not `working_set` ÷ it.
- Audit retention is the Grafana Cloud free tier's (~14 days), a lab limit: a real platform keeps
  them as long as compliance requires (AI Act Art. 19: ≥ 6 months for high-risk systems).
- **Agent activity dashboard** (`dashboards/agent-activity.json`; Grafana Cloud → Dashboards →
  New → Import, pick the Logs data source): calls over time, refusals, top tools per agent, the
  records; filters agent (`azp`), user `sub`, tool, decision (regexes). In Grafana Cloud Logs the
  attributes are structured metadata with `.` → `_` (`http_response_status_code`).
  `scripts/check.sh` fails if a dashboard queries a field or metric nobody sends (`scripts/lib/dashboard_fields.py`;
  re-check its default fields when the agentgateway pin moves). `agent` is the Keycloak client: a hosted agent's exchanged token carries
  its own (`contoso-assistant`), the jira-digest agent is `jira-digest-agent` with a service-account
  `sub`. "What did agent X do as user Y" in Explore:

  ```logql
  {service_name="lab-gateway"} | agent="contoso-assistant" | sub="<keycloak-user-uuid>"
  sum by (tool, decision) (count_over_time({service_name="lab-gateway"} | agent="contoso-assistant" | sub="<keycloak-user-uuid>" [24h]))
  ```
- e2e: logs and the collector's own pod metrics go to detailed `debug` exporters (its log), read by smokes.
- Clients: label pods `lab.ai/otel-client=true`. The gateway proxy has its own rule (4317 only).
- `metric_relabel_configs` drop whole metric names to stay < 1000 series (each rule commented).
- Egress: public :443, 15020 to the gateway proxy, the kubelet's 10250. Self-metrics on pod port 8888 (no Service).
- The values ConfigMap has `substitute: disabled`, so `${env:…}` is never touched by Flux.

**Secret** (owner): `observability/grafana-cloud-otlp`, keys `endpoint` (ends `/otlp`),
`username`, `password` (`metrics:write`, `traces:write`, `logs:write` only). Read at start: restart the
Deployment after rotation.

Docs: chart 0.178.2, collector v0.163 (`otlphttpexporter`, `prometheusreceiver`, `kubeletstatsreceiver`, `basicauthextension`).
