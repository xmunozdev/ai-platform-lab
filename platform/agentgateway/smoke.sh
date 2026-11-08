#!/usr/bin/env bash
# #10 AC2-AC8: controller + Gateway lab-gateway in platform (AC1 is in platform/agentgateway-crds).
# The network checks start long-lived probe pods (label smoke=agentgateway) and delete them on exit.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
# shellcheck disable=SC1091
source ./chart.env
P=platform
CTRL_SEL=app.kubernetes.io/name=agentgateway,app.kubernetes.io/instance=agentgateway
PROXY_SEL=gateway.networking.k8s.io/gateway-name=lab-gateway
CTRL_IMAGE=cr.agentgateway.dev/controller:v1.7.0
PROXY_IMAGE=cr.agentgateway.dev/agentgateway:v1.7.0
IMAGE=busybox:1.37
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() { k delete pod -A -l smoke=agentgateway --ignore-not-found --timeout=60s >/dev/null 2>&1; }
trap cleanup EXIT
cleanup # leftovers of an interrupted run
cond() { k "$@" -o jsonpath='{range .status.conditions[*]}{.type}={.status} {end}' 2>&1; }

# AC2
got="$(cond get gatewayclass agentgateway)"
if [[ " $got" == *" Accepted=True "* ]]; then ok "AC2 GatewayClass agentgateway is Accepted=True"
else bad "AC2 GatewayClass agentgateway is Accepted=True: $got"; fi

# AC3: Programmed alone is not enough (it was seen True while the proxy crash-looped).
got="$(cond -n $P get gateway lab-gateway)"
if [[ " $got" == *" Programmed=True "* ]]; then ok "AC3 Gateway platform/lab-gateway is Programmed=True"
else bad "AC3 Gateway platform/lab-gateway is Programmed=True: $got"; fi
got="$(cond -n $P get deployment lab-gateway)"
ready="$(k -n $P get deployment lab-gateway -o jsonpath='{.status.readyReplicas}' 2>/dev/null)"
if [[ " $got" == *" Available=True "* && "${ready:-0}" -ge 1 ]]; then ok "AC3 proxy Deployment lab-gateway is Available ($ready ready)"
else bad "AC3 proxy Deployment lab-gateway is Available: $got, ready=${ready:-0}"; fi

# AC4
if out="$(k get namespace agentgateway-system 2>&1)"; then bad "AC4 namespace agentgateway-system does not exist: $out"
elif grep -q NotFound <<<"$out"; then ok "AC4 namespace agentgateway-system does not exist"
else bad "AC4 namespace agentgateway-system does not exist: $out"; fi
n_ctrl="$(k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" --field-selector=status.phase=Running -o name 2>/dev/null | wc -l)"
n_proxy="$(k -n $P get pods -l "$PROXY_SEL" --field-selector=status.phase=Running -o name 2>/dev/null | wc -l)"
elsewhere="$(k get pods -A -l "$CTRL_SEL" -o jsonpath='{range .items[*]}{.metadata.namespace}{"\n"}{end}' 2>/dev/null; k get pods -A -l "$PROXY_SEL" -o jsonpath='{range .items[*]}{.metadata.namespace}{"\n"}{end}' 2>/dev/null)"
if ((n_ctrl >= 1 && n_proxy >= 1)) && ! grep -qv "^$P\$" <<<"$elsewhere"; then
  ok "AC4 controller and proxy pods run in $P only"
else bad "AC4 controller and proxy pods run in $P only: controller=$n_ctrl proxy=$n_proxy, namespaces: $(sort -u <<<"$elsewhere" | tr '\n' ' ')"; fi
SA=system:serviceaccount:$P:agentgateway
mine="$(k auth can-i create deployments -n $P --as="$SA" 2>&1)"
other="$(k auth can-i create deployments -n tools --as="$SA" 2>&1)"
if [[ "$mine" != yes ]]; then bad "AC4 controller can't create Deployments outside $P: control failed, can't in $P either ($mine)"
elif [[ "$other" == no ]]; then ok "AC4 controller can create Deployments in $P but not in tools"
else bad "AC4 controller can't create Deployments outside $P: tools says '$other'"; fi

# AC5: requests and limits on every container of both pods; proxy's equal AgentgatewayParameters;
# the sum of memory limits leaves >= 1Gi of the 1536Mi quota for agentregistry and Postgres.
RES='{range .items[*].spec.initContainers[*]}{.name} {.resources.requests.cpu} {.resources.requests.memory} {.resources.limits.cpu} {.resources.limits.memory}{"\n"}{end}{range .items[*].spec.containers[*]}{.name} {.resources.requests.cpu} {.resources.requests.memory} {.resources.limits.cpu} {.resources.limits.memory}{"\n"}{end}'
rows="$(k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" -o jsonpath="$RES" 2>&1; k -n $P get pods -l "$PROXY_SEL" -o jsonpath="$RES" 2>&1)"
missing="$(awk 'NF && NF < 5 {print $1}' <<<"$rows" | sort -u | tr '\n' ' ')"
if [[ -n "$rows" && -z "$missing" ]]; then ok "AC5 every controller and proxy container has CPU/memory requests and limits"
else bad "AC5 every controller and proxy container has CPU/memory requests and limits: missing on '${missing:-no pods}'"; fi
want="$(k -n $P get agentgatewayparameters lab-gateway -o jsonpath='{.spec.resources.requests.cpu} {.spec.resources.requests.memory} {.spec.resources.limits.cpu} {.spec.resources.limits.memory}' 2>&1)"
got="$(k -n $P get deployment lab-gateway -o jsonpath='{.spec.template.spec.containers[0].resources.requests.cpu} {.spec.template.spec.containers[0].resources.requests.memory} {.spec.template.spec.containers[0].resources.limits.cpu} {.spec.template.spec.containers[0].resources.limits.memory}' 2>&1)"
if [[ -n "${want// /}" && "$want" == "$got" ]]; then ok "AC5 proxy resources come from AgentgatewayParameters ($got)"
else bad "AC5 proxy resources come from AgentgatewayParameters: parameters '$want', proxy '$got'"; fi
# Memory limits of the running pods, in Mi (the values here use Mi; anything else fails the check).
sum="$(awk 'NF == 5 {v=$5; if (v ~ /Mi$/) s += v+0; else bad=1} END {print bad ? "?" : s+0}' <<<"$rows")"
if [[ "$sum" != "?" ]] && ((sum > 0 && sum <= 512)); then ok "AC5 memory limits total ${sum}Mi <= 512Mi (>= 1Gi of the 1536Mi quota left)"
else bad "AC5 memory limits total <= 512Mi: got '${sum}' (Mi; ? = a unit other than Mi)"; fi

# AC6: running images and the Helm release are exactly v1.7.0.
imgs="$(k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1) | $(k -n $P get pods -l "$PROXY_SEL" -o jsonpath='{.items[*].spec.containers[*].image}' 2>&1)"
if [[ "$imgs" == "$CTRL_IMAGE | $PROXY_IMAGE" ]]; then ok "AC6 controller and proxy run $CTRL_IMAGE and $PROXY_IMAGE"
else bad "AC6 controller and proxy run $CTRL_IMAGE and $PROXY_IMAGE: got $imgs"; fi
got="$(helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" list --filter "^$RELEASE\$" -o json 2>&1)"
if grep -q "\"chart\":\"agentgateway-$CHART_VERSION\"" <<<"$got" && grep -q '"status":"deployed"' <<<"$got"; then
  ok "AC6 Helm release $RELEASE is chart agentgateway-$CHART_VERSION, deployed"
else bad "AC6 Helm release $RELEASE is chart agentgateway-$CHART_VERSION, deployed: $got"; fi

# AC7: NetworkPolicies. Probes run from pods that have been up for $SETTLE s: a fresh pod is open
# until the policy controller programs it. Restricted-compliant, with the labels under test.
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
start_probe() { # namespace name labels
  k -n "$1" run "$2" --image="$IMAGE" --restart=Never --labels="smoke=agentgateway,$3" \
    --overrides='{"spec":{"terminationGracePeriodSeconds":1,"containers":[{"name":"c","image":"'"$IMAGE"'","command":["sleep","600"],'"$spec"'}]}}' >/dev/null 2>&1
}
# Controller-labelled probe without `agentgateway=agentgateway`, so the controller Service and
# ReplicaSet don't select it. Proxy-labelled probe with the class label the controller admits.
start_probe $P smoke-ctrl "$CTRL_SEL"
start_probe $P smoke-proxy "$PROXY_SEL,gateway.networking.k8s.io/gateway-class-name=agentgateway"
start_probe $P smoke-none "role=other"
start_probe tools smoke-client "role=client"
for p in $P/smoke-ctrl $P/smoke-proxy $P/smoke-none tools/smoke-client; do
  k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1
done
sleep "$SETTLE"
# TCP connect test: prints OPEN or CLOSED.
tcp() { k -n "$1" exec "$2" -- sh -c "nc -z -w 5 $3 $4 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }
api="$(tcp $P smoke-ctrl kubernetes.default.svc 443)"
xds="$(tcp $P smoke-proxy agentgateway.$P.svc 9978)"
if [[ "$api" == OPEN ]]; then ok "AC7 controller pods can reach the API server"
else bad "AC7 controller pods can reach the API server: $api"; fi
if [[ "$xds" == OPEN ]]; then ok "AC7 proxy pods can reach the controller's xDS port 9978"
else bad "AC7 proxy pods can reach the controller's xDS port 9978: $xds"; fi
if [[ "$api" != OPEN || "$xds" != OPEN ]]; then
  echo "SKIP AC7 other platform pods reach neither (a control above failed, so blocking proves nothing)"
elif [[ "$(tcp $P smoke-none kubernetes.default.svc 443)" == CLOSED && "$(tcp $P smoke-none agentgateway.$P.svc 9978)" == CLOSED ]]; then
  ok "AC7 other platform pods reach neither the API server nor xDS"
else bad "AC7 other platform pods reach neither the API server nor xDS: one is open"; fi
# Blocked check: tools -> proxy. Control: the API server's service proxy reaches the listener
# from the node (not subject to pod NetworkPolicies) and gets agentgateway's answer.
svc_type="$(k -n $P get service lab-gateway -o jsonpath='{.spec.type}' 2>&1)"
if [[ "$svc_type" == ClusterIP ]]; then ok "AC7 proxy Service lab-gateway is ClusterIP (no host port)"
else bad "AC7 proxy Service lab-gateway is ClusterIP: got $svc_type"; fi
control="$(k get --raw "/api/v1/namespaces/$P/services/http:lab-gateway:80/proxy/" -v=8 2>&1)"
if ! grep -q "route not found" <<<"$control"; then
  echo "SKIP AC7 a pod in tools can't reach the proxy (control: the listener didn't answer via the API server: $(grep -m1 -oE 'Response Status: .*' <<<"$control"))"
elif [[ "$(tcp tools smoke-client lab-gateway.$P.svc 80)" == CLOSED ]]; then
  ok "AC7 a pod in tools can't reach the proxy (the listener answers via the API server)"
else bad "AC7 a pod in tools can't reach the proxy: tools reached lab-gateway:80"; fi

# AC8: a second install.sh changes nothing (objects keep their generation, pods keep their UIDs).
# e2e only: on the VM smoke.sh stays read-only (no extra Helm revision per deploy).
snap() {
  k -n $P get deployment/agentgateway deployment/lab-gateway agentgatewayparameters/lab-gateway gateway/lab-gateway \
    networkpolicy/agentgateway-controller networkpolicy/lab-gateway-proxy \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name}={.metadata.generation} {end}' 2>&1
  k -n $P get pods -l "$CTRL_SEL,agentgateway=agentgateway" -o jsonpath='{.items[*].metadata.uid}' 2>&1
  k -n $P get pods -l "$PROXY_SEL" -o jsonpath=' {.items[*].metadata.uid}' 2>&1
}
if [[ "${LAB_ENV:-}" != e2e ]]; then
  echo "SKIP AC8 a second install.sh changes nothing (checked in e2e; smoke is read-only on the VM)"
elif before="$(snap)"; ! out="$(./install.sh 2>&1)"; then bad "AC8 a second install.sh changes nothing: install failed: $(tail -3 <<<"$out")"
elif after="$(snap)"; [[ "$before" == "$after" ]]; then ok "AC8 a second install.sh changes nothing"
else bad "AC8 a second install.sh changes nothing: before '$before', after '$after'"; fi

exit $fail
