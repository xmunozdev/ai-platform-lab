#!/usr/bin/env bash
# #13 AC1-AC7: OTel collector in observability, OTLP in from labelled clients, export to Grafana
# Cloud (VM) or the Jaeger stand-in (e2e). The network checks start probe pods (label
# smoke=observability) and delete them on exit. On the VM, AC3 sends one synthetic span
# (service.name=lab-smoke) per run to Grafana Cloud.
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
CHART_NAME="${CHART##*/}" # oci://.../opentelemetry-collector -> the name helm list shows
O=observability
SEL=app.kubernetes.io/name=opentelemetry-collector,app.kubernetes.io/instance=otel-collector
IMAGE_WANT=otel/opentelemetry-collector-k8s:0.163.2
EXPORTER=otlp_http/grafana
FAKE_PASSWORD=fake-e2e-otlp-password # e2e/secrets.yaml
EXCEPT='0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16'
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

# AC1: chart and image pins, one replica in a Deployment, no cluster-wide RBAC.
got="$(helm_list "$NAMESPACE" "$RELEASE")"
if grep -q "\"chart\":\"$CHART_NAME-$CHART_VERSION\"" <<<"$got" && grep -q '"status":"deployed"' <<<"$got"; then
  ok "#13 AC1 Helm release $RELEASE is chart $CHART_NAME-$CHART_VERSION, deployed"
else bad "#13 AC1 Helm release $RELEASE is chart $CHART_NAME-$CHART_VERSION, deployed: $got"; fi
imgs="$(k -n $O get pods -l "$SEL" -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1)"
if [[ "$imgs" == "$IMAGE_WANT" ]]; then ok "#13 AC1 collector runs $IMAGE_WANT"
else bad "#13 AC1 collector runs $IMAGE_WANT: got '$imgs'"; fi
reps="$(k -n $O get deployment otel-collector -o jsonpath='{.spec.replicas}' 2>&1)"
ds="$(k -n $O get daemonset,statefulset -l "$SEL" -o name 2>&1)"
if [[ "$reps" == 1 && -z "$ds" ]]; then ok "#13 AC1 mode deployment with 1 replica"
else bad "#13 AC1 mode deployment with 1 replica: replicas='$reps', other workloads '$ds'"; fi
manifest=""; secrets_readable "$NAMESPACE" && manifest="$(helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" get manifest "$RELEASE" 2>&1)"
crb="$(k get clusterrole,clusterrolebinding -l app.kubernetes.io/instance=otel-collector -o name 2>&1)"
# Without Helm's manifest (lab-smoke), the live ClusterRole(Binding)s by label decide alone.
if { [[ -z "$manifest" ]] || { grep -q "^kind: Deployment$" <<<"$manifest" && ! grep -qE '^kind: ClusterRole(Binding)?$' <<<"$manifest"; }; } && [[ -z "$crb" ]]; then
  ok "#13 AC1 the release creates no ClusterRole or ClusterRoleBinding"
else bad "#13 AC1 the release creates no ClusterRole or ClusterRoleBinding: $(grep -E '^kind: ClusterRole' <<<"$manifest" | sort -u | xargs) $crb"; fi

# AC2: Ready, resources, security context, memory_limiter + batch in every pipeline.
ready="$(k -n $O get pods -l "$SEL" -o jsonpath='{.items[*].status.conditions[?(@.type=="Ready")].status}' 2>&1)"
if [[ "$ready" == True ]]; then ok "#13 AC2 collector pod is Ready"
else bad "#13 AC2 collector pod is Ready: '$ready'"; fi
C='{.items[0].spec.containers[0]'
res="$(k -n $O get pods -l "$SEL" -o jsonpath="$C.resources.requests.cpu} $C.resources.requests.memory} $C.resources.limits.cpu} $C.resources.limits.memory}" 2>&1)"
if [[ "$(wc -w <<<"$res")" == 4 ]]; then ok "#13 AC2 collector has CPU/memory requests and limits ($res)"
else bad "#13 AC2 collector has CPU/memory requests and limits: '$res'"; fi
X='{.items[0].spec'
sec="$(k -n $O get pods -l "$SEL" -o jsonpath="nonroot=$X.securityContext.runAsNonRoot}$X.containers[0].securityContext.runAsNonRoot} escalation=$X.containers[0].securityContext.allowPrivilegeEscalation} drop=$X.containers[0].securityContext.capabilities.drop}" 2>&1)"
if [[ "$sec" == nonroot=true*" escalation=false drop="*'"ALL"'* ]]; then ok "#13 AC2 runAsNonRoot, no privilege escalation, all capabilities dropped"
else bad "#13 AC2 runAsNonRoot, no privilege escalation, all capabilities dropped: '$sec'"; fi
# Helm's computed values (chart defaults merged with values.yaml, i.e. the config the collector
# runs) as JSON, so no PyYAML is needed on the VM.
limit="$(awk '{print $4}' <<<"$res")"
vals=""; secrets_readable "$NAMESPACE" && vals="$(helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" get values "$RELEASE" --all -o json 2>&1)"
got="$(python3 -c '
import json, sys
v = json.loads(sys.argv[1]); lim = sys.argv[2]
c = v["config"]; ml = c["processors"]["memory_limiter"]; p = c["service"]["pipelines"]
assert lim.endswith("Mi"), "memory limit not in Mi: " + lim
mib = int(lim[:-2])
assert 0 < ml["limit_mib"] <= 0.8 * mib, "limit_mib %s vs limit %s" % (ml["limit_mib"], lim)
assert 0 < ml["spike_limit_mib"] < ml["limit_mib"], "spike_limit_mib %s" % ml["spike_limit_mib"]
names = sorted(k for k, x in p.items() if x)
assert names == ["metrics", "traces"], "pipelines " + str(names)
for k in names:
    assert p[k]["processors"] == ["memory_limiter", "batch"], k + ": " + str(p[k]["processors"])
print("limit_mib %s of %s; traces, metrics: memory_limiter, batch" % (ml["limit_mib"], lim))
' "$vals" "$limit" 2>&1 | tail -1)"
if [[ "$got" == limit_mib* ]]; then ok "#13 AC2 $got"
elif [[ -z "$vals" ]]; then echo "SKIP #13 AC2 memory_limiter and batch from the Helm values ($SMOKE_NO_HELM)"
else bad "#13 AC2 pipelines use memory_limiter (sized to the limit) and batch: $got"; fi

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

# AC3: a labelled client in tools sends one span over OTLP/HTTP JSON; it reaches the export target.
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
if [[ "$code" == 200 ]]; then ok "#13 AC3 a labelled client in tools POSTs a span to :4318/v1/traces (200)"; ac3=1
else bad "#13 AC3 a labelled client in tools POSTs a span to :4318/v1/traces: '$code'"; fi
sent="$sent0" failed="$failed0"
for _ in $(seq 1 15); do
  sent="$(metric otelcol_exporter_sent_spans)" failed="$(metric otelcol_exporter_send_failed_spans)"
  [[ "$sent" -gt "$sent0" || "$failed" -gt "$failed0" ]] && break
  sleep 2
done
if [[ "$sent" -gt "$sent0" && "$failed" == "$failed0" ]]; then
  ok "#13 AC3 $EXPORTER sent spans $sent0 -> $sent, send_failed stays $failed"
else bad "#13 AC3 $EXPORTER sent spans goes up, send_failed doesn't: sent $sent0 -> $sent, failed $failed0 -> $failed"; fi
if e2e; then
  found=""
  for _ in $(seq 1 15); do
    found="$(k get --raw "/api/v1/namespaces/$O/services/http:jaeger:16686/proxy/api/traces/$TID" 2>/dev/null)"
    grep -q "\"traceID\":\"$TID\"" <<<"$found" && break
    sleep 2
  done
  if grep -q "\"traceID\":\"$TID\"" <<<"$found"; then ok "#13 AC3 the span is found by trace ID $TID in the Jaeger stand-in"
  else bad "#13 AC3 the span is found by trace ID $TID in the Jaeger stand-in: ${found:0:200}"; fi
fi

# AC4: unlabelled pods can't reach 4317/4318. Control: the labelled client's 200 above.
# In e2e, smoke-egress-ctl's own egress allows the collector, so its CLOSED proves that the
# collector's ingress rule is selective (not just the caller's default-deny egress).
for port in 4317 4318; do
  if ((ac3 == 0)); then echo "SKIP #13 AC4 an unlabelled tools pod can't reach the collector on $port (control: labelled client failed)"
  elif [[ "$(tcp tools smoke-otel-none otel-collector.$O.svc $port)" == CLOSED ]]; then
    ok "#13 AC4 an unlabelled tools pod can't reach the collector on $port (a labelled one gets 200)"
  else bad "#13 AC4 an unlabelled tools pod can't reach the collector on $port: it connected"; fi
  if ! e2e; then echo "SKIP #13 AC4 collector ingress rejects unlabelled pods whose egress allows it on $port (e2e helper policy)"
  elif ((ac3 == 0)); then echo "SKIP #13 AC4 collector ingress rejects unlabelled pods whose egress allows it on $port (control failed)"
  elif [[ "$(tcp $O smoke-egress-ctl otel-collector.$O.svc $port)" == CLOSED ]]; then
    ok "#13 AC4 collector ingress rejects unlabelled pods whose egress allows it on $port"
  else bad "#13 AC4 collector ingress rejects unlabelled pods whose egress allows it on $port: it connected"; fi
done

# AC5: collector egress is TCP 443 to public IPs only, with the gateway proxy's except-list. The
# one other rule is #71's scrape of the gateway proxy (15020, pod selector, checked there).
all="$(k -n $O get networkpolicy otel-collector -o jsonpath='{range .spec.egress[*]}{.ports[*].port}:{.to[*].ipBlock.cidr}:{.to[*].ipBlock.except}{"\n"}{end}' 2>&1)"
pol="$(grep -vx '15020::' <<<"$all")"
gw="$(k -n platform get networkpolicy lab-gateway-proxy -o jsonpath='{.spec.egress[*].to[*].ipBlock.except}' 2>/dev/null | tr -d '[]"' | tr ',' ' ')"
# Not deployed in this run (e2e): compare with the gateway proxy policy in Git instead.
[[ -z "$gw" ]] && gw="$(grep -m1 -oE 'except: \[[^]]*\]' ../agentgateway/manifests/network-policies.yaml 2>/dev/null | sed 's/except: //' | tr -d '[]' | tr ',' ' ' | xargs)"
mine="$(awk -F: '{print $3}' <<<"$pol" | tr -d '[]"' | tr ',' ' ' | xargs)"
if [[ "$(wc -l <<<"$pol")" == 1 && "$pol" == 443:0.0.0.0/0:* && "$mine" == "$EXCEPT" && "$gw" == "$EXCEPT" ]]; then
  ok "#13 AC5 collector egress is only TCP 443 to 0.0.0.0/0 except private ranges, same list as lab-gateway-proxy"
else bad "#13 AC5 collector egress is only TCP 443 to public IPs with the gateway proxy except-list (plus #71's 15020): '$all', gateway '$gw'"; fi
pub="$(tcp $O smoke-otel-egress 1.1.1.1 443)"
if [[ "$pub" == OPEN ]]; then ok "#13 AC5 a collector-labelled pod reaches public 1.1.1.1:443"
elif strict; then bad "#13 AC5 a collector-labelled pod reaches public 1.1.1.1:443: $pub"
else echo "SKIP #13 AC5 a collector-labelled pod reaches public 1.1.1.1:443 (no direct internet here: $pub)"; fi
if ! e2e; then echo "SKIP #13 AC5 a collector-labelled pod can't reach a private pod IP on 443 (e2e helper policies)"
else
  tip="$(k -n $O get pod smoke-target -o jsonpath='{.status.podIP}' 2>/dev/null)"
  if [[ -z "$tip" || "$(tcp $O smoke-egress-ctl "$tip" 443)" != OPEN ]]; then
    echo "SKIP #13 AC5 a collector-labelled pod can't reach a private pod IP on 443 (control: target ${tip:-without IP} not reachable)"
  elif [[ "$(tcp $O smoke-otel-egress "$tip" 443)" == CLOSED ]]; then
    ok "#13 AC5 a collector-labelled pod can't reach a private pod IP on 443 ($tip; the control pod can)"
  else bad "#13 AC5 a collector-labelled pod can't reach a private pod IP on 443: reached $tip"; fi
fi

# AC6: the credential comes from Secret grafana-cloud-otlp via env vars and basicauth.
if ! secrets_readable $O; then echo "SKIP #13 AC6, #139 AC5 the owner's Secrets and check-secret*.sh ($SMOKE_NO_SECRETS)"
else
  if ! out="$(./check-secret.sh $O 2>&1)"; then bad "#13 AC6 check-secret.sh fails when the Secret is missing: control failed, the Secret in $O isn't seen ($out)"
  elif out="$(./check-secret.sh tools 2>&1)"; then bad "#13 AC6 check-secret.sh fails when the Secret is missing: passed in tools"
  elif grep -q 'grafana-cloud-otlp' <<<"$out" && grep -q '#70' <<<"$out"; then ok "#13 AC6 check-secret.sh fails with a clear message when the Secret is missing"
  else bad "#13 AC6 check-secret.sh fails with a clear message when the Secret is missing: '$out'"; fi
  # #139 AC5: Flux applies the release whatever the Secret; the preflight is now this smoke check,
  # with check-secret.sh's own message.
  if out="$(./check-secret.sh $O 2>&1)"; then ok "#139 AC5 Secret grafana-cloud-otlp is present in $O ($out)"
  else bad "#139 AC5 Secret grafana-cloud-otlp is present in $O: $out"; fi
fi
envs="$(k -n $O get deployment otel-collector -o jsonpath='{range .spec.template.spec.containers[0].env[*]}{.name}={.valueFrom.secretKeyRef.name}/{.valueFrom.secretKeyRef.key}{" "}{end}' 2>&1)"
cm="$(k -n $O get configmap otel-collector -o jsonpath='{.data.relay}' 2>&1)"
if [[ "$envs" == *"GRAFANA_OTLP_ENDPOINT=grafana-cloud-otlp/endpoint"* && "$envs" == *"GRAFANA_OTLP_USERNAME=grafana-cloud-otlp/username"* \
  && "$envs" == *"GRAFANA_OTLP_PASSWORD=grafana-cloud-otlp/password"* && "$cm" == *"\${env:GRAFANA_OTLP_PASSWORD}"* \
  && "$cm" == *'authenticator: basicauth/grafana'* ]]; then
  ok "#13 AC6 the exporter authenticates with basicauth/grafana from env vars of Secret grafana-cloud-otlp"
else bad "#13 AC6 the exporter authenticates with basicauth/grafana from env vars of Secret grafana-cloud-otlp: env '$envs'"; fi
if ! e2e; then echo "SKIP #13 AC6 the password is in no log, ConfigMap or chart value (the fake value is only known in e2e)"
else
  logs="$(k -n $O logs -l "$SEL" --tail=-1 2>&1)"
  if [[ -n "$pod" && "$logs$cm$vals$manifest" != *"$FAKE_PASSWORD"* ]]; then ok "#13 AC6 the password is in no log, ConfigMap or chart value"
  else bad "#13 AC6 the password is in no log, ConfigMap or chart value"; fi
fi

# AC7: a second install.sh changes nothing (objects keep generation and resourceVersion, the
# pod keeps its UID). e2e only: on the VM smoke.sh stays read-only (no extra Helm revision).
snap() {
  k -n $O get deployment/otel-collector configmap/otel-collector service/otel-collector serviceaccount/otel-collector \
    networkpolicy/otel-collector networkpolicy/otel-clients \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name}={.metadata.generation}/{.metadata.resourceVersion} {end}' 2>&1
  for ns in platform identity tools agents; do
    k -n $ns get networkpolicy/otel-clients -o jsonpath='{.metadata.namespace}/otel-clients={.metadata.resourceVersion} ' 2>&1
  done
  k -n $O get pods -l "$SEL" -o jsonpath='{.items[*].metadata.uid}' 2>&1
}
if ! e2e; then echo "SKIP #13 AC7 a second install.sh changes nothing (checked in e2e; smoke is read-only on the VM)"
elif before="$(snap)"; ! out="$(./install.sh 2>&1)"; then bad "#13 AC7 a second install.sh changes nothing: install failed: $(tail -3 <<<"$out")"
elif after="$(snap)"; [[ "$before" == "$after" ]]; then ok "#13 AC7 a second install.sh changes nothing"
else bad "#13 AC7 a second install.sh changes nothing: before '$before', after '$after'"; fi

# #139 AC1/AC7: Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/observability || fail=1

exit $fail
