#!/usr/bin/env bash
# #80 AC2-AC6: Gateway public-gateway in platform, the lab's only public entry (ADR 0016). AC1 is
# in platform/cert-manager; AC7 (checks from the internet) runs in the Edge check workflow.
# "The internet" is a hostNetwork curl pod (namespace lab-smoke, as in platform/keycloak) that calls the
# LoadBalancer IP with --resolve, so requests take the public path: ServiceLB, listener, route.
# The AC6 probes in platform carry the proxy's labels or none. Probes carry smoke=public-gateway.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
P=platform
AUTH=auth.lab.xmunoz.dev
CODE=code.lab.xmunoz.dev
ISSUER=https://$AUTH/realms/lab-admin
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
# Where a failed control must not hide a check: the VM and CI runners have direct internet.
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  k -n $P delete pod -l smoke=public-gateway --ignore-not-found --timeout=60s >/dev/null 2>&1
  k -n $SMOKE_NODE_NS delete pod -l smoke=public-gateway --ignore-not-found --timeout=60s >/dev/null 2>&1
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run
cond() { k "$@" -o jsonpath='{range .status.conditions[*]}{.type}={.status} {end}' 2>&1; }

# ---------------------------------------------------------------- probes
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
probe() { # namespace name labels image command-json [hostNetwork]
  k -n "$1" run "$2" --image="$4" --restart=Never --labels="smoke=public-gateway,$3" \
    --overrides='{"spec":{"hostNetwork":'"${6:-false}"',"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$4"'","command":'"$5"','"$spec"'}]}}' >/dev/null 2>&1
}
SLEEP='["sleep","900"]'
probe $SMOKE_NODE_NS smoke-pgw-node "role=internet" "$CURL_IMAGE" "$SLEEP" true
# The proxy's labels, without app.kubernetes.io/name, so Service public-gateway doesn't select it.
probe $P smoke-pgw "gateway.networking.k8s.io/gateway-name=public-gateway,gateway.networking.k8s.io/gateway-class-name=agentgateway,lab.ai/keycloak-client=true" "$IMAGE" "$SLEEP"
probe $P smoke-solver "acme.cert-manager.io/http01-solver=true" "$IMAGE" '["httpd","-f","-p","8089","-h","/tmp"]'
probe $P smoke-none "role=other" "$IMAGE" "$SLEEP"
# The proxy's egress policy applies, but without lab.ai/keycloak-client: Keycloak must refuse it.
probe $P smoke-pgw-nolabel "gateway.networking.k8s.io/gateway-name=public-gateway" "$IMAGE" "$SLEEP"
for p in $SMOKE_NODE_NS/smoke-pgw-node $P/smoke-pgw $P/smoke-solver $P/smoke-none $P/smoke-pgw-nolabel; do
  k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1
done
sleep "$SETTLE"
LB="$(k -n $P get svc public-gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null)"
RES=(--resolve "$AUTH:80:$LB" --resolve "$AUTH:443:$LB" --resolve "$CODE:80:$LB" --resolve "$CODE:443:$LB")
# pcurl <curl args>: from "the internet"; prints the body, then the HTTP status on the last line.
# -k: AC3 checks the certificate itself (Pebble and the runner's trust store vary; Deploy verifies the prod chain from the internet).
pcurl() { k -n $SMOKE_NODE_NS exec smoke-pgw-node -- curl -sSk -m 20 "${RES[@]}" -w '\n%{http_code}' "$@" 2>&1; }
code() { tail -1 <<<"$1"; }
# tcp <pod> "<host> <port>": OPEN or CLOSED, from that pod in platform.
tcp() { k -n $P exec "$1" -- sh -c "nc -z -w 5 $2 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }

# ---------------------------------------------------------------- AC2 Gateway, listeners, Service
lst() { k -n $P get gateway public-gateway -o jsonpath="{range .status.listeners[?(@.name==\"$1\")].conditions[*]}{.type}={.status} {end}" 2>&1; }
gw="$(cond -n $P get gateway public-gateway)"; lh="$(lst http)"; ls="$(lst https)"
if [[ " $gw" == *" Programmed=True "* && " $lh" == *" Programmed=True "* && " $lh" == *" ResolvedRefs=True "* &&
  " $ls" == *" Programmed=True "* && " $ls" == *" ResolvedRefs=True "* ]]; then
  ok "#80 AC2 Gateway public-gateway and its listeners http, https are Programmed with refs resolved"
else bad "#80 AC2 Gateway public-gateway and its listeners are Programmed: $gw / http: $lh / https: $ls"; fi
got="$(k -n $P get gateway public-gateway -o jsonpath='{range .spec.listeners[*]}{.name}/{.port}/{.protocol}/{.tls.mode}/{.tls.certificateRefs[0].name} {end}' 2>&1)"
if [[ "$got" == "http/80/HTTP// https/443/HTTPS/Terminate/public-gateway-tls " ]]; then
  ok "#80 AC2 listener http on 80, https on 443 terminating TLS with Secret public-gateway-tls"
else bad "#80 AC2 listener http on 80, https on 443 terminating TLS: $got"; fi
got="$(k -n $P get svc public-gateway -o jsonpath='{.spec.type} {.spec.ports[*].port} np={.spec.ports[*].nodePort}' 2>&1)"
if [[ "$got" == "LoadBalancer 80 443 np=" && -n "$LB" ]]; then ok "#80 AC2 Service public-gateway is a LoadBalancer on 80/443 ($LB), no NodePorts"
else bad "#80 AC2 Service public-gateway is a LoadBalancer on 80/443, no NodePorts: $got, ip=${LB:-none}"; fi
want="$(k -n $P get agentgatewayparameters lab-gateway -o jsonpath='{.spec.resources}' 2>&1)"
got="$(k -n $P get deployment public-gateway -o jsonpath='{.spec.template.spec.containers[0].resources}' 2>&1)"
ready="$(k -n $P get deployment public-gateway -o jsonpath='{.status.readyReplicas}' 2>/dev/null)"
if [[ "${ready:-0}" -ge 1 && "$got" == "$want" ]]; then ok "#80 AC2 proxy Deployment public-gateway is ready, sized like lab-gateway ($got)"
else bad "#80 AC2 proxy Deployment public-gateway is ready, sized like lab-gateway: ready=${ready:-0} $got vs $want"; fi
# 301 to https, path and query kept, no port in the Location. Plain HTTP serves nothing else.
for u in "http://$AUTH/x?y=1" "http://$AUTH/realms/lab-admin/.well-known/openid-configuration" "http://$CODE/"; do
  got="$(k -n $SMOKE_NODE_NS exec smoke-pgw-node -- curl -sS -m 20 "${RES[@]}" -o /dev/null -w '%{http_code} %{redirect_url}' "$u" 2>&1)"
  want="https://${u#http://}"
  if [[ "$got" == "301 $want" ]]; then ok "#80 AC2 $u -> 301 $want"
  else bad "#80 AC2 $u -> 301 $want: $got"; fi
done

# ---------------------------------------------------------------- AC3 Certificate
got="$(cond -n $P get certificate public-gateway-tls)"
sans="$(k -n $P get certificate public-gateway-tls -o jsonpath='{.spec.dnsNames}' 2>&1)"
if [[ " $got" == *" Ready=True "* && "$sans" == "[\"$AUTH\",\"$CODE\"]" ]]; then ok "#80 AC3 Certificate public-gateway-tls is Ready for $AUTH and $CODE"
else bad "#80 AC3 Certificate public-gateway-tls is Ready for both names: $got $sans"; fi
issuer="$(k -n $P get certificate public-gateway-tls -o jsonpath='{.spec.issuerRef.name}' 2>&1)"
got="$(cond get clusterissuer "$issuer")"
if [[ " $got" == *" Ready=True "* ]]; then ok "#80 AC3 ClusterIssuer $issuer is Ready"
else bad "#80 AC3 ClusterIssuer $issuer is Ready: $got"; fi
if e2e; then want_issuer="Pebble"; else want_issuer="Let's Encrypt"; fi
# The public certificate only (tls.crt), never tls.key; compared, not printed.
# lab-smoke (VM verify) can't read the Secret: it checks issuer and names only, and says so.
secret_crt="" compare=1 same_how="serves Secret public-gateway-tls's certificate"
if secrets_readable $P; then
  secret_crt="$(k -n $P get secret public-gateway-tls -o jsonpath='{.data.tls\.crt}' 2>/dev/null | base64 -d 2>/dev/null |
    sed -n '1,/-----END CERTIFICATE-----/p' | tr -d ' \n')"
else compare=0 same_how="serves a certificate (not compared with the Secret: $SMOKE_NO_SECRETS)"; fi
same() { [[ -n "$served" ]] && { ((compare == 0)) || [[ "$served" == "$secret_crt" ]]; }; }
for host in $AUTH $CODE; do
  info="$(k -n $SMOKE_NODE_NS exec smoke-pgw-node -- curl -sk -m 20 "${RES[@]}" -o /dev/null -w '%{certs}' "https://$host/" 2>&1)"
  leaf="$(sed -n '1,/-----END CERTIFICATE-----/p' <<<"$info")"
  served="$(sed -n '/-----BEGIN/,/-----END/p' <<<"$leaf" | tr -d ' \n')"
  iss="$(grep -m1 '^Issuer:' <<<"$leaf")"
  san="$(grep -m1 '^X509v3 Subject Alternative Name:' <<<"$leaf")"
  if same && [[ "$iss" == *"$want_issuer"* && "$san" == *"DNS:$AUTH"* && "$san" == *"DNS:$CODE"* ]]; then
    ok "#80 AC3 https://$host $same_how, issued by $want_issuer, for both names"
  else bad "#80 AC3 https://$host $same_how from $want_issuer: same=$(same && echo yes || echo no) $iss $san"; fi
done

# ---------------------------------------------------------------- AC4 auth.lab.xmunoz.dev
out="$(pcurl "https://$AUTH/realms/lab-admin/.well-known/openid-configuration")"
disc_ok=0
if [[ "$(code "$out")" == 200 ]] && got="$(sed '$d' <<<"$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["issuer"], d["token_endpoint"])' 2>&1)" &&
  [[ "$got" == "$ISSUER $ISSUER/protocol/openid-connect/token" ]]; then
  disc_ok=1
  # token_endpoint follows the request (backchannel-dynamic): https proves the forwarded headers.
  ok "#80 AC4 discovery through public-gateway: issuer $ISSUER, token endpoint on https://$AUTH"
else bad "#80 AC4 discovery through public-gateway shows issuer $ISSUER: $(code "$out") ${got:-$(head -c 200 <<<"$out")}"; fi
# The forwarded headers are set by the route, so a client's own values change nothing.
out="$(pcurl -H 'X-Forwarded-Proto: http' -H 'X-Forwarded-Host: evil.example' -H 'X-Forwarded-Port: 8443' \
  "https://$AUTH/realms/lab-admin/.well-known/openid-configuration")"
got="$(sed '$d' <<<"$out" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token_endpoint"])' 2>&1)"
if [[ "$(code "$out")" == 200 && "$got" == "$ISSUER/protocol/openid-connect/token" ]]; then
  ok "#80 AC4 spoofed X-Forwarded-Proto/Host/Port from a client don't reach Keycloak"
else bad "#80 AC4 spoofed X-Forwarded-* from a client don't reach Keycloak: $(code "$out") $got"; fi
# The login page and every /resources asset it loads (the 200s are the controls for the 404s).
login="$(pcurl "https://$AUTH/realms/lab-admin/protocol/openid-connect/auth?client_id=opencode-web&response_type=code&scope=openid&redirect_uri=https%3A%2F%2F$CODE%2Foauth2%2Fcallback")"
mapfile -t assets < <(sed '$d' <<<"$login" | grep -o '"/resources/[^"]*"' | tr -d '"' | sort -u)
bad_assets=""
for a in "${assets[@]}"; do [[ "$(code "$(pcurl -o /dev/null "https://$AUTH$a")")" == 200 ]] || bad_assets+=" $a"; done
login_ok=0
if [[ "$(code "$login")" == 200 && ${#assets[@]} -gt 0 && -z "$bad_assets" ]]; then
  login_ok=1; ok "#80 AC4 the lab-admin login page and its ${#assets[@]} /resources assets answer 200"
else bad "#80 AC4 the lab-admin login page and its /resources assets answer 200: page $(code "$login"), ${#assets[@]} assets, failing:$bad_assets"; fi
# #20 AC1/AC3: realm contoso's login page for lab-cli (PKCE S256, any loopback port) is public.
# The challenge is the RFC 7636 example; nothing is redeemed.
out="$(pcurl "https://$AUTH/realms/contoso/protocol/openid-connect/auth?client_id=lab-cli&response_type=code&scope=openid&redirect_uri=http%3A%2F%2F127.0.0.1%3A8765%2Fcb&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM&code_challenge_method=S256")"
if [[ "$(code "$out")" == 200 && "$out" == *'id="kc-form-login"'* ]]; then ok "#20 AC3 realm contoso's login page for lab-cli (PKCE, loopback redirect) answers 200 through public-gateway"
else bad "#20 AC3 realm contoso's login page for lab-cli answers 200 through public-gateway: $(code "$out") $(sed '$d' <<<"$out" | grep -o 'kc-feedback-text[^<]*<[^<]*' | head -1)"; fi
if ((disc_ok == 0 || login_ok == 0)); then echo "SKIP #80 AC4 other paths on $AUTH return 404 (control failed)"
else
  wrong=""
  for p in /admin/ /admin/master/console/ /admin/realms/lab-admin /realms/master/.well-known/openid-configuration \
    /realms/master/protocol/openid-connect/auth / /realms/lab-adminX/ /realms/ /metrics /health /js/keycloak.js; do
    c="$(code "$(pcurl -o /dev/null "https://$AUTH$p")")"; [[ "$c" == 404 ]] || wrong+=" $p=$c"
  done
  if [[ -z "$wrong" ]]; then ok "#80 AC4 /admin, /realms/master, / and other paths on $AUTH return 404"
  else bad "#80 AC4 /admin, /realms/master and other paths return 404:$wrong"; fi
  # Traversal tricks never reach another realm: agentgateway rejects a non-normalized path (400)
  # before routing, or the normalized path has no route (404).
  wrong=""
  for p in /realms/lab-admin/../master/.well-known/openid-configuration /realms/lab-admin/%2e%2e/master/.well-known/openid-configuration \
    /realms/lab-admin/..%2fmaster/.well-known/openid-configuration /resources/..%2f..%2fadmin/ "/resources/..;/admin/"; do
    out="$(pcurl --path-as-is "https://$AUTH$p")"
    c="$(code "$out")"; [[ ("$c" == 400 || "$c" == 404) && "$out" != *realms/master* ]] || wrong+=" $p=$c"
  done
  if [[ -z "$wrong" ]]; then ok "#80 AC4 path traversal to the master realm or /admin is refused (400 at the proxy or 404)"
  else bad "#80 AC4 path traversal to the master realm or /admin is refused:$wrong"; fi
fi
# Keycloak only on auth. code.lab.xmunoz.dev answers 404 until platform/oauth2-proxy (#82) adds
# its route; then everything there needs a login first (302 to auth, or 401).
CODE_ROUTED=0
k -n $P get httproute public-gateway-code >/dev/null 2>&1 && CODE_ROUTED=1
if ((CODE_ROUTED)); then want_code="302|401"; else want_code=404; fi
out="$(pcurl "https://$CODE/realms/lab-admin/.well-known/openid-configuration")"; c="$(code "$out")"
if [[ "$c" =~ ^($want_code)$ && "$out" != *'"issuer"'* ]]; then ok "#80 AC4 $CODE doesn't serve Keycloak ($c)"
else bad "#80 AC4 $CODE doesn't serve Keycloak (want $want_code): $c"; fi

# ---------------------------------------------------------------- AC5 model API not public
# Control: the same calls answer on lab-gateway through its loopback NodePort (from the node); with
# no token that answer is 401 (#22).
BODY='{"model":"fast","messages":[{"role":"user","content":"hi"}],"max_tokens":1}'
ctl="$(k -n $SMOKE_NODE_NS exec smoke-pgw-node -- curl -sS -m 30 -o /dev/null -w '%{http_code}' http://127.0.0.1:30080/v1/models 2>&1)"
if [[ "$ctl" != 401 ]]; then bad "#80 AC5 control: /v1/models answers on lab-gateway's loopback NodePort: $ctl"
  echo "SKIP #80 AC5 /v1/* through public-gateway return 404 (control failed)"
else
  wrong=""
  for base in "https://$AUTH" "https://$CODE" "https://$LB" "http://$LB"; do
    c="$(code "$(pcurl -o /dev/null "$base/v1/models")")"
    c2="$(code "$(pcurl -o /dev/null -H 'content-type: application/json' -d "$BODY" "$base/v1/chat/completions")")"
    if [[ "$base" == http://* ]]; then [[ "$c" == 301 && "$c2" == 301 ]] || wrong+=" $base=$c/$c2"
    elif [[ "$base" == "https://$CODE" ]] && ((CODE_ROUTED)); then [[ "$c" =~ ^(302|401)$ && "$c2" =~ ^(302|401)$ ]] || wrong+=" $base=$c/$c2"
    else [[ "$c" == 404 && "$c2" == 404 ]] || wrong+=" $base=$c/$c2"; fi
  done
  if [[ -z "$wrong" ]]; then ok "#80 AC5 /v1/models and /v1/chat/completions return 404 over https (code.lab behind its login: 302/401; 301 on http); they answer on lab-gateway"
  else bad "#80 AC5 /v1/* through public-gateway return 404:$wrong"; fi
fi
got="$(k get svc -A -o jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name}:{.spec.type}:{.spec.ports[*].nodePort}{"\n"}{end}' 2>&1 | grep -v ':ClusterIP:' | sort | tr '\n' ' ')"
lgw="$(k -n $P get svc lab-gateway -o jsonpath='{.spec.type}' 2>&1)"
if [[ "$lgw" == ClusterIP && "$got" == "identity/keycloak-nodeport:NodePort:30081 platform/lab-gateway-nodeport:NodePort:30080 platform/public-gateway:LoadBalancer: " ]]; then
  ok "#80 AC5 lab-gateway is ClusterIP; the only LoadBalancer is public-gateway; NodePorts are 30080/30081 (loopback)"
else bad "#80 AC5 lab-gateway is ClusterIP and public-gateway the only LoadBalancer: lab-gateway=$lgw, others: $got"; fi

# ---------------------------------------------------------------- AC6 NetworkPolicies
pol="$(k -n $P get networkpolicy public-gateway-proxy -o jsonpath='{.spec.ingress[*].from[*].ipBlock.cidr} {.spec.ingress[*].ports[*].port}' 2>&1)"
if [[ "$pol" == "0.0.0.0/0 80 443" ]]; then ok "#80 AC6 the proxy admits anyone on its listener pod ports 80 and 443 only"
else bad "#80 AC6 the proxy admits anyone on its listener pod ports 80 and 443 only: $pol"; fi
sip="$(k -n $P get pod smoke-solver -o jsonpath='{.status.podIP}' 2>/dev/null)"
kc="keycloak.identity.svc.cluster.local 8080"; sol="${sip:-0.0.0.0} 8089"; xds="agentgateway 9978"
# Controls: a pod with the proxy's labels uses each egress path.
ctl=""; for t in "$kc" "$sol" "$xds"; do [[ "$(tcp smoke-pgw "$t")" == OPEN ]] || ctl+=" ${t// /:}"; done
if [[ -z "$ctl" ]]; then ok "#80 AC6 a pod with the proxy's labels reaches Keycloak, an HTTP-01 solver and xDS (controls)"
  if out="$(for t in "$kc" "$sol" "$xds"; do tcp smoke-none "$t"; done | sort -u)"; [[ "$out" == CLOSED ]]; then
    ok "#80 AC6 an unlabelled pod can't use the proxy's egress paths (Keycloak, solver, xDS)"
  else bad "#80 AC6 an unlabelled pod can't use the proxy's egress paths: $(tr '\n' ' ' <<<"$out")"; fi
  if [[ "$(tcp smoke-pgw-nolabel "$kc")" == CLOSED ]]; then
    ok "#80 AC6 Keycloak refuses a pod with the proxy's egress policy but no lab.ai/keycloak-client label"
  else bad "#80 AC6 Keycloak refuses a pod without lab.ai/keycloak-client: open"; fi
  open=""
  for t in "lab-gateway 80" "otel-collector.observability.svc.cluster.local 4317" "keycloak-postgres.identity.svc.cluster.local 5432"; do
    [[ "$(tcp smoke-pgw "$t")" == CLOSED ]] || open+=" ${t// /:}"
  done
  if [[ -z "$open" ]]; then ok "#80 AC6 the proxy can't reach lab-gateway, the OTel collector or Postgres"
  else bad "#80 AC6 the proxy can't reach other in-cluster services: open$open"; fi
else bad "#80 AC6 a pod with the proxy's labels uses its egress paths: failed$ctl"
  echo "SKIP #80 AC6 an unlabelled pod can't use the proxy's egress paths (control failed)"
fi
# No internet egress. Control: the node reaches the same address.
INET='1.1.1.1 443'
nodeok="$(k -n $SMOKE_NODE_NS exec smoke-pgw-node -- sh -c "nc -z -w 5 $INET && echo OPEN || echo CLOSED" 2>&1 | tail -1)"
if [[ "$nodeok" != OPEN ]]; then
  if strict; then bad "#80 AC6 the proxy has no internet egress: control: the node can't reach ${INET// /:}"
  else echo "SKIP #80 AC6 the proxy has no internet egress (control: no direct internet here)"; fi
elif [[ "$(tcp smoke-pgw "$INET")" == CLOSED ]]; then ok "#80 AC6 the proxy has no internet egress (the node reaches ${INET// /:}, the proxy can't)"
else bad "#80 AC6 the proxy has no internet egress: reached ${INET// /:}"; fi

# ---------------------------------------------------------------- #141 Flux applies it
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
FK=public-gateway
# AC2: install.sh's waits are the Kustomization's health checks (dependsOn and the wait shape are
# flux_ready's, #138): Gateway Programmed, the proxy Deployment, Certificate Ready, timeout >= 5m.
got="$(k -n flux-system get kustomization $FK -o json 2>/dev/null | python3 -c 'import json, re, sys
s = json.load(sys.stdin)["spec"]; t = s.get("timeout", "")
m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", t) if t else None
secs = sum(int(x or 0) * f for x, f in zip(m.groups(), (3600, 60, 1))) if m else 0
hc = {(h["kind"], h.get("namespace"), h["name"]) for h in s.get("healthChecks") or []}
want = {("Gateway", "platform", "public-gateway"), ("Deployment", "platform", "public-gateway"), ("Certificate", "platform", "public-gateway-tls")}
ex = {e["kind"]: e.get("current", "") for e in s.get("healthCheckExprs") or []}
miss = [f"{k}/{n}" for k, _, n in sorted(want - hc)]
miss += [k for k, c in (("Gateway", "Programmed"), ("Certificate", "Ready")) if "'"'"'%s'"'"'" % c not in ex.get(k, "")]
print("ok" if secs >= 300 and not miss else "timeout %s, missing: %s" % (t or "-", " ".join(miss) or "-"))' 2>&1)"
if [[ "$got" == ok ]]; then ok "#141 AC2 Kustomization $FK waits (timeout >= 5m) for Gateway Programmed, Deployment $FK, Certificate Ready"
else bad "#141 AC2 Kustomization $FK waits for Gateway Programmed, the proxy and Certificate Ready: $got"; fi
# AC3: nothing of e2e/ (Pebble and its policies) is in what Flux applies; in e2e the stand-ins came
# first, and the CoreDNS entry written before Flux holds the LoadBalancer IP the proxy got.
inv="$(k -n flux-system get kustomization $FK -o jsonpath='{range .status.inventory.entries[*]}{.id}{"\n"}{end}' 2>&1)"
e2eobjs="$(kubectl kustomize e2e 2>/dev/null | sed -n 's/^  name: //p' | sort -u | xargs)"
hit=""; for n in $e2eobjs; do grep -q "_${n}_" <<<"$inv" && hit+=" $n"; done
if [[ -z "$inv" || -z "$e2eobjs" ]]; then bad "#141 AC3 no e2e object in Kustomization $FK: inventory or e2e/ empty"
elif [[ -n "$hit" ]]; then bad "#141 AC3 no e2e object in Kustomization $FK: found$hit"
else ok "#141 AC3 Kustomization $FK applies none of e2e/ ($e2eobjs)"; fi
if e2e; then
  lb="$(k -n $P get svc public-gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>&1)"
  dns="$(k -n kube-system get configmap coredns-custom -o jsonpath='{.data.public-gateway\.server}' 2>&1)"
  if [[ -n "$lb" ]] && grep -qF "$lb $AUTH $CODE" <<<"$dns"; then ok "#141 AC3 CoreDNS maps $AUTH and $CODE to the LoadBalancer IP $lb"
  else bad "#141 AC3 CoreDNS maps the public names to the LoadBalancer IP '$lb': $(xargs <<<"$dns")"; fi
fi
flux_ready platform/public-gateway || fail=1

exit $fail
