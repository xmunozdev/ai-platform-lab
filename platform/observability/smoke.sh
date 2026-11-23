#!/usr/bin/env bash
# OTel collector: OTLP in from labelled clients only, export to Grafana Cloud (VM) or the Jaeger
# stand-in (e2e), egress to public 443 only, and the exporter's password never leaks. Probe pods
# carry smoke=observability. On the VM, sends one synthetic span (service.name=lab-smoke) per run.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
# shellcheck disable=SC1091
source ./chart.env
O=observability
SEL=app.kubernetes.io/name=opentelemetry-collector,app.kubernetes.io/instance=otel-collector
EXPORTER=otlp_http/grafana
FAKE_PASSWORD=fake-e2e-otlp-password # e2e/secrets.yaml
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k delete pod -A -l smoke=observability --ignore-not-found --timeout=60s >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run
pod="$(k -n $O get pods -l "$SEL" --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"

# Probe pods, up for $SETTLE s before use: a fresh pod is open until the policy controller
# programs it. Restricted-compliant, with the labels under test.
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
start_probe() { # namespace name labels [image [command-json [pod-securityContext-json]]]
  local img="${4:-$IMAGE}" cmd="${5:-[\"sleep\",\"600\"]}" psc="${6:-{\}}"
  k -n "$1" run "$2" --image="$img" --restart=Never --labels="smoke=observability,$3" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"securityContext":'"$psc"',"containers":[{"name":"c","image":"'"$img"'","command":'"$cmd"','"$spec"'}]}}' >/dev/null 2>&1
}
start_probe tools smoke-otel-client "lab.ai/otel-client=true" "$CURL_IMAGE"
start_probe tools smoke-otel-none "role=other"
# Collector-labelled, but not selected by the collector Service (it lacks the chart's labels).
start_probe $O smoke-otel-egress "lab.ai/otel-collector=true"
probes=(tools/smoke-otel-client tools/smoke-otel-none "$O/smoke-otel-egress")
if e2e; then
  start_probe $O smoke-target "smoke-role=egress-target" "$IMAGE" '["httpd","-f","-p","443","-h","/tmp"]' \
    '{"sysctls":[{"name":"net.ipv4.ip_unprivileged_port_start","value":"0"}]}'
  start_probe $O smoke-egress-ctl "smoke-role=egress-control"
  probes+=("$O/smoke-target" "$O/smoke-egress-ctl")
fi
for p in "${probes[@]}"; do
  k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1
done
sleep "$SETTLE"
tcp() { k -n "$1" exec "$2" -- sh -c "nc -z -w 5 $3 $4 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }

# A labelled client in tools sends one span over OTLP/HTTP JSON; it reaches the export target.
# The collector's self-metrics (port 8888) are read through the API server's pod proxy: node
# traffic is always admitted, so no ingress rule or Service port is needed for them.
metric() { # metric name -> sum over the series of $EXPORTER (absent = 0)
  k get --raw "/api/v1/namespaces/$O/pods/http:$pod:8888/proxy/metrics" 2>/dev/null |
    awk -v m="$1" -v e="exporter=\"$EXPORTER\"" 'index($0, m "{") == 1 && index($0, e) {s += $NF} END {print s + 0}'
}
hex() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }
TID="$(hex 16)" SID="$(hex 8)" now="$(date +%s)"
span='{"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"lab-smoke"}}]},"scopeSpans":[{"scope":{"name":"lab-smoke"},"spans":[{"traceId":"'"$TID"'","spanId":"'"$SID"'","name":"smoke","kind":1,"startTimeUnixNano":"'"${now}000000000"'","endTimeUnixNano":"'"${now}100000000"'"}]}]}]}'
sent0="$(metric otelcol_exporter_sent_spans)" failed0="$(metric otelcol_exporter_send_failed_spans)"
code="$(k -n tools exec smoke-otel-client -- curl -sS -o /dev/null -w '%{http_code}' -m 10 --retry 3 --retry-all-errors \
  -H 'Content-Type: application/json' -d "$span" "http://otel-collector.$O.svc:4318/v1/traces" 2>&1 | tail -1)"
ac3=0
if [[ "$code" == 200 ]]; then ok "a labelled client in tools POSTs a span to :4318/v1/traces (200)"; ac3=1
else bad "a labelled client in tools POSTs a span to :4318/v1/traces: '$code'"; fi
sent="$sent0" failed="$failed0"
for _ in $(seq 1 15); do
  sent="$(metric otelcol_exporter_sent_spans)" failed="$(metric otelcol_exporter_send_failed_spans)"
  [[ "$sent" -gt "$sent0" || "$failed" -gt "$failed0" ]] && break
  sleep 2
done
if [[ "$sent" -gt "$sent0" && "$failed" == "$failed0" ]]; then
  ok "$EXPORTER sent spans $sent0 -> $sent, send_failed stays $failed"
else bad "$EXPORTER sent spans goes up, send_failed doesn't: sent $sent0 -> $sent, failed $failed0 -> $failed"; fi
if e2e; then
  found=""
  for _ in $(seq 1 15); do
    found="$(k get --raw "/api/v1/namespaces/$O/services/http:jaeger:16686/proxy/api/traces/$TID" 2>/dev/null)"
    grep -q "\"traceID\":\"$TID\"" <<<"$found" && break
    sleep 2
  done
  if grep -q "\"traceID\":\"$TID\"" <<<"$found"; then ok "the span is found by trace ID $TID in the Jaeger stand-in"
  else bad "the span is found by trace ID $TID in the Jaeger stand-in: ${found:0:200}"; fi
fi

# Unlabelled pods can't reach 4317/4318. Control: the labelled client's 200 above.
# In e2e, smoke-egress-ctl's own egress allows the collector, so its CLOSED proves that the
# collector's ingress rule is selective (not just the caller's default-deny egress).
for port in 4317 4318; do
  if ((ac3 == 0)); then echo "SKIP an unlabelled tools pod can't reach the collector on $port (control: labelled client failed)"
  elif [[ "$(tcp tools smoke-otel-none otel-collector.$O.svc $port)" == CLOSED ]]; then
    ok "an unlabelled tools pod can't reach the collector on $port (a labelled one gets 200)"
  else bad "an unlabelled tools pod can't reach the collector on $port: it connected"; fi
  if ! e2e; then echo "SKIP collector ingress rejects unlabelled pods whose egress allows it on $port (e2e helper policy)"
  elif ((ac3 == 0)); then echo "SKIP collector ingress rejects unlabelled pods whose egress allows it on $port (control failed)"
  elif [[ "$(tcp $O smoke-egress-ctl otel-collector.$O.svc $port)" == CLOSED ]]; then
    ok "collector ingress rejects unlabelled pods whose egress allows it on $port"
  else bad "collector ingress rejects unlabelled pods whose egress allows it on $port: it connected"; fi
done

pub="$(tcp $O smoke-otel-egress 1.1.1.1 443)"
if [[ "$pub" == OPEN ]]; then ok "a collector-labelled pod reaches public 1.1.1.1:443"
elif strict; then bad "a collector-labelled pod reaches public 1.1.1.1:443: $pub"
else echo "SKIP a collector-labelled pod reaches public 1.1.1.1:443 (no direct internet here: $pub)"; fi
if ! e2e; then echo "SKIP a collector-labelled pod can't reach a private pod IP on 443 (e2e helper policies)"
else
  tip="$(k -n $O get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  if [[ -z "$tip" || "$(tcp $O smoke-egress-ctl "$tip" 443)" != OPEN ]]; then
    echo "SKIP a collector-labelled pod can't reach a private pod IP on 443 (control: target ${tip:-without IP} not reachable)"
  elif [[ "$(tcp $O smoke-otel-egress "$tip" 443)" == CLOSED ]]; then
    ok "a collector-labelled pod can't reach a private pod IP on 443 ($tip; the control pod can)"
  else bad "a collector-labelled pod can't reach a private pod IP on 443: reached $tip"; fi
fi

if ! e2e; then echo "SKIP the password is in no log, ConfigMap or chart value (the fake value is only known in e2e)"
else
  logs="$(k -n $O logs -l "$SEL" --tail=-1 2>&1)"
  cm="$(k -n $O get configmap otel-collector -o jsonpath='{.data.relay}' 2>&1)"
  vals="$(helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" get values "$RELEASE" --all -o json 2>&1)"
  manifest="$(helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" get manifest "$RELEASE" 2>&1)"
  if [[ -n "$pod" && "$logs$cm$vals$manifest" != *"$FAKE_PASSWORD"* ]]; then ok "the password is in no log, ConfigMap or chart value"
  else bad "the password is in no log, ConfigMap or chart value"; fi
fi

# Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/observability || fail=1

exit $fail
