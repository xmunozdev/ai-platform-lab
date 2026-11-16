#!/usr/bin/env bash
# #80 AC1: cert-manager (pinned chart, Gateway API on) in its own namespace with the infra/k3s
# baseline, requests/limits on every pod, and only the network paths it needs. Issuance itself is
# checked by platform/public-gateway (AC3). Probes carry smoke=cert-manager.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/lib/smoke.sh"
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
# shellcheck disable=SC1091
source ./chart.env
N=$NAMESPACE
IMAGE=busybox:1.37
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() { k -n "$N" delete pod -l smoke=cert-manager --ignore-not-found --timeout=60s >/dev/null 2>&1; return 0; }
trap cleanup EXIT
cleanup # leftovers of an interrupted run

# Baseline: PSA labels, quota and the two network baseline policies (infra/k3s checks their values).
got="$(k get namespace "$N" -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}' 2>&1)"
pols="$(k -n "$N" get networkpolicy default-deny allow-dns -o name 2>&1 | wc -l)"
quota="$(k -n "$N" get resourcequota memory -o name 2>&1)"
if [[ "$got" == baseline && "$pols" == 2 && "$quota" == resourcequota/memory ]]; then
  ok "#80 AC1 namespace $N has the infra/k3s baseline (PSA, quota, default-deny + DNS)"
else bad "#80 AC1 namespace $N has the infra/k3s baseline: enforce=$got netpols=$pols quota=$quota"; fi

# Release pinned, Deployments up, images on the chart's version.
rel="$(helm --kube-context "$KUBE_CONTEXT" -n "$N" list -f "^$RELEASE\$" -o json 2>&1 |
  python3 -c 'import json,sys; r=json.load(sys.stdin); print(r[0]["chart"], r[0]["status"]) if r else print("none")' 2>&1)"
if [[ "$rel" == "cert-manager-$CHART_VERSION deployed" ]]; then ok "#80 AC1 Helm release $RELEASE is cert-manager-$CHART_VERSION, deployed"
else bad "#80 AC1 Helm release $RELEASE is cert-manager-$CHART_VERSION, deployed: $rel"; fi
for d in cert-manager cert-manager-cainjector cert-manager-webhook; do
  got="$(k -n "$N" get deployment "$d" -o jsonpath='{.status.readyReplicas} {.spec.template.spec.containers[*].image}' 2>&1)"
  if [[ "$got" =~ ^[1-9][0-9]*\ quay.io/jetstack/[a-z-]+:$CHART_VERSION$ ]]; then ok "#80 AC1 Deployment $d is ready on $CHART_VERSION"
  else bad "#80 AC1 Deployment $d is ready on $CHART_VERSION: $got"; fi
done

# Requests and limits on every container of every pod, the Job and the solver pods included.
missing="$(k -n "$N" get pods -o json 2>&1 | python3 -c 'import json,sys
for p in json.load(sys.stdin)["items"]:
    for c in p["spec"].get("initContainers", []) + p["spec"]["containers"]:
        r = c.get("resources", {})
        if not all(r.get(a, {}).get(b) for a in ("requests", "limits") for b in ("cpu", "memory")):
            print(p["metadata"]["name"] + "/" + c["name"])' 2>&1)"
args="$(k -n "$N" get deployment cert-manager -o jsonpath='{.spec.template.spec.containers[0].args}' 2>&1)"
if [[ -z "$missing" && "$args" == *acme-http01-solver-resource-limits-memory=64Mi* && "$args" == *acme-http01-solver-resource-request-cpu=10m* ]]; then
  ok "#80 AC1 every pod in $N has requests and limits, and so do the HTTP-01 solver pods"
else bad "#80 AC1 every pod in $N has requests and limits: missing [$missing], solver args: ${args:0:200}"; fi

# Gateway API support: the controller config enables it, and the controller started that controller.
cfg="$(k -n "$N" get configmap cert-manager -o jsonpath='{.data.config\.yaml}' 2>&1)"
if grep -A1 '^gatewayAPI:' <<<"$cfg" | grep -q '^ *enabled: true$'; then
  ok "#80 AC1 Gateway API support is on (config gatewayAPI.enabled: true)"
else bad "#80 AC1 Gateway API support is on: config is: $cfg"; fi

# The webhook answers: a Certificate without an issuer is denied by it (control: a valid one is
# admitted). Server-side dry runs: nothing is stored.
cert() { printf 'apiVersion: cert-manager.io/v1\nkind: Certificate\nmetadata: {name: smoke, namespace: %s}\nspec: {secretName: smoke, dnsNames: [smoke.example], %s}\n' "$N" "$1"; }
good="$(cert 'issuerRef: {name: x, kind: Issuer}' | k apply --dry-run=server -f - 2>&1)"
badc="$(cert 'issuerRef: {name: x, kind: Issuer}, duration: 1m' | k apply --dry-run=server -f - 2>&1)"
if [[ "$good" != *created* ]]; then bad "#80 AC1 the webhook admits a valid Certificate: $good"
elif [[ "$badc" == *'webhook.cert-manager.io'* && "$badc" == *denied* ]]; then
  ok "#80 AC1 the webhook admits a valid Certificate and denies an invalid one"
else bad "#80 AC1 the webhook denies an invalid Certificate: $badc"; fi
# #142 AC4: the VM verify identity may only dry-run Certificates (VAP lab-smoke-writes, infra/k3s):
# a real request would make cert-manager ask Let's Encrypt for one. Control: its dry run passes.
dry="$(cert 'issuerRef: {name: x, kind: Issuer}' | as_lab create --dry-run=server -f - 2>&1)"
real="$(cert 'issuerRef: {name: x, kind: Issuer}' | as_lab create -f - 2>&1)"
if [[ "$dry" != *created* ]]; then bad "#142 AC4 lab-smoke may dry-run a Certificate (control): $dry"
elif [[ "$real" == *lab-smoke-writes* && "$real" == *denied* ]]; then ok "#142 AC4 lab-smoke may dry-run a Certificate but not create one"
else
  bad "#142 AC4 lab-smoke can't create a real Certificate: $real"
  k -n "$N" delete certificate smoke --ignore-not-found >/dev/null 2>&1
fi

# Network: a pod with cert-manager's label reaches the API server; an unlabelled one can't.
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
probe() {
  k -n "$N" run "$1" --image="$IMAGE" --restart=Never --labels="smoke=cert-manager,$2" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"containers":[{"name":"c","image":"'"$IMAGE"'","command":["sleep","300"],'"$spec"'}]}}' >/dev/null 2>&1
}
probe smoke-cm "app.kubernetes.io/instance=cert-manager"
probe smoke-none "role=other"
for p in smoke-cm smoke-none; do k -n "$N" wait "pod/$p" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"
# The `kubernetes` Service: kube-router matches the node's port 6443 after DNAT.
tcp() { k -n "$N" exec "$1" -- sh -c 'nc -z -w 5 kubernetes.default.svc 443 && echo OPEN || echo CLOSED' 2>&1 | tail -1; }
if [[ "$(tcp smoke-cm)" != OPEN ]]; then
  bad "#80 AC1 a pod labelled like cert-manager reaches the API server (control)"
  echo "SKIP #80 AC1 an unlabelled pod in $N can't reach the API server (control failed)"
else
  ok "#80 AC1 a pod labelled like cert-manager reaches the API server (control)"
  if [[ "$(tcp smoke-none)" == CLOSED ]]; then ok "#80 AC1 an unlabelled pod in $N can't reach the API server"
  else bad "#80 AC1 an unlabelled pod in $N can't reach the API server: open"; fi
fi

# #138 AC6: Flux applies this component; its objects are Ready at the current revision.
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh # smoke.sh runs from its own folder
flux_ready platform/cert-manager || fail=1

exit $fail
