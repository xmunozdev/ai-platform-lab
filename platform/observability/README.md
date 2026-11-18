# observability (OTel collector)

One OTLP endpoint (`otel-collector.observability.svc` :4317/:4318) exporting traces and
metrics to Grafana Cloud (EU). Only the collector knows the vendor and has egress (like an
Azure Monitor agent). Metadata only, no prompt text (ADR 0014). Deps: `infra/k3s`, `agentgateway-crds`.

- Pipelines: otlp (+ prometheus scrape of `lab-gateway-metrics:15020`, 30 s) →
  `memory_limiter` → `batch` → `otlp_http/grafana`. No logs. No Kubernetes API access.
- Clients: label pods `lab.ai/otel-client=true`. The gateway proxy has its own rule (4317 only).
- `metric_relabel_configs` drop whole metric names to stay < 1000 series (each rule commented).
- Egress: public :443 only, plus 15020 to the gateway proxy.
- Self-metrics on pod port 8888 (no Service).
- The values ConfigMap has `substitute: disabled`, so `${env:…}` is never touched by Flux.

**Secret** (owner): `observability/grafana-cloud-otlp`, keys `endpoint` (ends `/otlp`),
`username`, `password` (`metrics:write`, `traces:write` only). Read at start: restart the
Deployment after rotation.

Docs: chart 0.178.2, collector v0.163 (`otlphttpexporter`, `prometheusreceiver`, `basicauthextension`).
