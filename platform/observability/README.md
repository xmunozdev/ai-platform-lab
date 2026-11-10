# Observability (OTel collector)

**Phase:** 3 · **Status:** collector live (#13), gateway traces (#14), gateway metrics (#71)

An OpenTelemetry collector in `observability`. Lab components send it OTLP (gRPC 4317, HTTP
4318) at `otel-collector.observability.svc`; it batches and exports **traces and metrics** to
Grafana Cloud free (EU). No logs pipeline. Default content policy: metadata only, no prompt or
response text (ADR 0014).

**Enterprise mapping:** L4 LLMOps observability (`docs/architecture.md` §4). Producers speak OTLP
to one in-cluster endpoint; only the collector knows the vendor, holds its token and has
egress, like an Azure Monitor agent / OTel collector in front of Application Insights. Swapping
the backend is a collector change, not a change to every component.

## How it works

- Upstream chart `opentelemetry-collector`, `mode: deployment`, 1 replica, image
  `otelcol-k8s`. No presets and no ClusterRole: the collector never calls the Kubernetes API.
- Pipelines `traces` and `metrics`: `otlp` (and `prometheus` for metrics) → `memory_limiter`
  (refuses data above 100 MiB of the 128Mi limit) → `batch` → `otlp_http/grafana`. The chart's
  default Jaeger/Zipkin receivers, self-scrape job, debug exporter and logs pipeline are removed
  (`null` in `values.yaml`, or replaced lists).
- The exporter authenticates with the `basicauth/grafana` extension. Endpoint, username and
  password come from Secret `grafana-cloud-otlp` as env vars, and the config only holds
  `${env:…}` references.
- **Clients:** label a pod `lab.ai/otel-client=true` in any lab namespace. The `otel-clients`
  policy in each namespace lets it reach the collector on 4317/4318, and the collector admits
  nothing else.
- **Gateway traces (#14):** the agentgateway proxy `lab-gateway` in `platform` is not labelled
  `otel-client`. The collector's ingress has its own rule for it, on 4317 (gRPC) only.
  `manifests/reference-grants.yaml` lets AgentgatewayPolicies in `platform` name Service
  `otel-collector`, and nothing else. The controller enforces it (ADR 0015). Without the grant,
  the gateway silently sends no spans. The span attributes are listed in
  `platform/agentgateway/README.md` → Tracing.
- **Gateway metrics (#71):** the `prometheus` receiver scrapes
  `lab-gateway-metrics.platform.svc.cluster.local:15020` every 30 s. It's a static target, so no
  service discovery and no RBAC. `metric_relabel_configs` drops whole metric names to stay well
  under 1000 series; each rule has a comment explaining why. The collector's egress allows the
  proxy on 15020, and the proxy admits only the collector there. The metric names and a Grafana
  query are in `platform/agentgateway/README.md` → Metrics.
- **Egress:** TCP 443 to public IPs only, with the same except-list as the gateway proxy (no
  private, CGNAT, link-local or loopback ranges), plus 15020 to the gateway proxy (scrape).
- Self-metrics (`otelcol_*`) are served on the pod IP at 8888, with no Service port and no
  policy. Smoke reads them through the API server's pod proxy (node traffic is always admitted).

## Secrets

| Secret | Namespace | Keys | Created by |
|---|---|---|---|
| `grafana-cloud-otlp` | observability | `endpoint` (OTLP gateway URL, ends in `/otlp`), `username` (stack instance ID), `password` (`glc_…` token, scopes `metrics:write`, `traces:write` only) | owner, on the VM (#70) |

Only `username` and `password` are secret. The endpoint is not a credential: it shows up in the
collector's self-metric labels (`server_address`) and in export-error logs.

`install.sh` stops before changing anything if the Secret or one of its keys is missing
(`check-secret.sh`, names only). The values are read when the pod starts, so after rotating the token
run `kubectl -n observability rollout restart deployment/otel-collector` on the VM. e2e uses a fake
Secret in `e2e/` that points at the Jaeger stand-in.

## Install

Deps: `infra/k3s`, `platform/agentgateway-crds` (the Gateway API CRDs provide ReferenceGrant).
`install.sh` (same on k3d and the VM, `KUBE_CONTEXT` and `LAB_ENV` required):

1. e2e only: apply `e2e/` (fake Secret, Jaeger v2 in-memory stand-in, helper policies).
2. `check-secret.sh observability`: stop with a pointer to #70 if the Secret is missing.
3. Apply `manifests/`: NetworkPolicies first, so the pod starts inside them, and the ReferenceGrant.
4. `helm upgrade --install otel-collector` with `values.yaml` (plus `values-e2e.yaml` in e2e),
   `--rollback-on-failure --wait`. `values-e2e.yaml` sends the `metrics` pipeline to a `debug`
   exporter, because the Jaeger stand-in stores traces only.

Re-running changes nothing: objects keep their generation and resourceVersion, and the pod keeps
its UID. Helm 4 still records a revision.

## Verify

The gateway's traces (#14) and metrics (#71) are checked in `platform/agentgateway/smoke.sh`.

`smoke.sh` (one check per AC of #13):

- AC1: chart 0.178.2 deployed, image 0.163.2, 1 replica, no ClusterRole(Binding).
- AC2: Ready, resources, non-root, no escalation, caps dropped, `memory_limiter` + `batch`.
- AC3: a labelled `tools` pod POSTs an OTLP/JSON span to `:4318/v1/traces` (200). Then
  `otelcol_exporter_sent_spans{exporter="otlp_http/grafana"}` rises and `…send_failed_spans`
  doesn't. In e2e the trace ID is also found in Jaeger. On the VM, each run sends one span with
  `service.name=lab-smoke` to Grafana Cloud.
- AC4: unlabelled pods can't reach 4317/4318 (the labelled client is the control).
- AC5: egress is only public 443 with the gateway's except-list (besides #71's scrape rule), and a collector-labelled probe
  can't reach a private pod IP on 443 (e2e).
- AC6: the Secret check fails clearly, the env vars come from `secretKeyRef`, and the fake
  password is in no log, ConfigMap or chart value (e2e).
- AC7: a second `install.sh` changes nothing (e2e).

## Resources

| Pod | Requests | Limits | Measured |
|---|---|---|---|
| otel-collector | 25m / 64Mi | 250m / 128Mi | ~25Mi idle on k3d, ~33Mi with the gateway scrape (#71); re-measure with `kubectl top` on the VM |
| jaeger (e2e only) | 10m / 32Mi | 200m / 96Mi | ~14Mi idle on k3d |

The chart sets `GOMEMLIMIT` to 80% of the limit. The `observability` quota is 512Mi.

## Docs (pinned versions)

- Chart 0.178.2: https://github.com/open-telemetry/opentelemetry-helm-charts/tree/opentelemetry-collector-0.178.2/charts/opentelemetry-collector
- Collector 0.163 `otlp_http` exporter: https://github.com/open-telemetry/opentelemetry-collector/tree/v0.163.0/exporter/otlphttpexporter
- `prometheus` receiver: https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/v0.163.0/receiver/prometheusreceiver
- `basicauth` extension: https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/v0.163.0/extension/basicauthextension
- Internal telemetry (`otelcol_exporter_*`): https://opentelemetry.io/docs/collector/internal-telemetry/
- Jaeger 2.23 (e2e stand-in): https://www.jaegertracing.io/docs/2.23/
