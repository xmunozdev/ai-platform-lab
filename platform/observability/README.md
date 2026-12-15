# observability (OTel collector)

One OTLP endpoint (`otel-collector.observability.svc` :4317/:4318) exporting traces,
metrics and logs to Grafana Cloud (EU). Only the collector knows the vendor and has egress (like an
Azure Monitor agent). Metadata only, no prompt text (ADR 0014). Deps: `infra/k3s`, `agentgateway-crds`.

- Pipelines: otlp (+ prometheus scrape of `lab-gateway-metrics:15020`, 30 s) →
  `memory_limiter` → `batch` → `otlp_http/grafana`; logs (otlp only) are lab-gateway's audit
  records (ADR 0036). No Kubernetes API access.
- Audit retention is the Grafana Cloud free tier's (~14 days), a lab limit: a real platform keeps
  them as long as compliance requires (AI Act Art. 19: ≥ 6 months for high-risk systems).
- e2e: logs go to a detailed `debug` exporter (the collector's own log), read by the rovo-mcp smoke.
- Clients: label pods `lab.ai/otel-client=true`. The gateway proxy has its own rule (4317 only).
- `metric_relabel_configs` drop whole metric names to stay < 1000 series (each rule commented).
- Egress: public :443 only, plus 15020 to the gateway proxy.
- Self-metrics on pod port 8888 (no Service).
- The values ConfigMap has `substitute: disabled`, so `${env:…}` is never touched by Flux.

**Secret** (owner): `observability/grafana-cloud-otlp`, keys `endpoint` (ends `/otlp`),
`username`, `password` (`metrics:write`, `traces:write`, `logs:write` only). Read at start: restart the
Deployment after rotation.

Docs: chart 0.178.2, collector v0.163 (`otlphttpexporter`, `prometheusreceiver`, `basicauthextension`).
