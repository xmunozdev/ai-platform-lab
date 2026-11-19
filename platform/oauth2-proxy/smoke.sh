#!/usr/bin/env bash
# #82 AC1-AC6: oauth2-proxy in agents, the Keycloak login in front of Open WebUI at
# code.lab.xmunoz.dev (ADRs 0016, 0018).
# "The browser" is browser.sh: a hostNetwork curl pod (namespace lab-smoke) on the public path.
# AC4 (and the logged-in parts of AC1, AC2, AC5) run in e2e only: the smoke creates a throwaway
# user in realm lab-admin and deletes it on exit. On the VM the owner's login is the Verify issue.
# Probes carry smoke=oauth2-proxy.
set -uo pipefail
: "${KUBE_CONTEXT:?}"
cd "$(dirname "$0")" || exit 1
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
# shellcheck source=scripts/lib/smoke.sh
source ../../scripts/lib/smoke.sh
# shellcheck source=platform/oauth2-proxy/browser.sh
source ./browser.sh
fail=0
ok() { echo "ok $1"; }
bad() { echo "FAIL $1"; fail=1; }
A=agents
P=platform
I=identity
ISSUER=https://$AUTH/realms/lab-admin
KC_SVC=http://keycloak.identity.svc.cluster.local:8080/realms/lab-admin/protocol/openid-connect
O2P_IMAGE=quay.io/oauth2-proxy/oauth2-proxy:v7.15.6@sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048
IMAGE=busybox:1.37
CURL_IMAGE=curlimages/curl:8.22.0
NODE=smoke-o2p-node
USER82=smoke-82
EMAIL=smoke-82@contoso.example
SETTLE=10 # seconds for the policy controller to program a new pod (infra/k3s/README.md)
e2e() { [[ "${LAB_ENV:-}" == e2e ]]; }
# Where a failed internet control must not hide a check: the VM and CI runners have direct internet.
strict() { [[ "${LAB_ENV:-}" == vm || "${GITHUB_ACTIONS:-}" == true ]]; }
USER_CREATED=0
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  if ((USER_CREATED)); then br_user delete "$USER82" >/dev/null 2>&1; fi
  for ns in $A $P $SMOKE_NODE_NS; do k -n "$ns" delete pod -l smoke=oauth2-proxy --ignore-not-found --timeout=60s >/dev/null 2>&1; done
  return 0
}
trap cleanup EXIT
cleanup # leftovers of an interrupted run
if e2e; then br_user delete "$USER82" >/dev/null 2>&1; fi # a user left by a killed run

# ---------------------------------------------------------------- probes
spec='"resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"cpu":"100m","memory":"32Mi"}},"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}'
probe() { # namespace name labels image [hostNetwork]
  k -n "$1" run "$2" --image="$4" --restart=Never --labels="smoke=oauth2-proxy,$3" \
    --overrides='{"spec":{"hostNetwork":'"${5:-false}"',"terminationGracePeriodSeconds":1,'"$SMOKE_NODE_POD"',"containers":[{"name":"c","image":"'"$4"'","command":["sleep","900"],'"$spec"'}]}}' >/dev/null 2>&1
}
probe $SMOKE_NODE_NS $NODE "role=browser" "$CURL_IMAGE" true
# oauth2-proxy's policy labels, without `app`, so Service oauth2-proxy doesn't select it.
probe $A smoke-o2p "app.kubernetes.io/name=oauth2-proxy,lab.ai/keycloak-client=true,lab.ai/chat-client=true" "$IMAGE"
probe $A smoke-o2p-none "role=other" "$IMAGE"
# The public-gateway proxy's policy label, without the ones its Service selects.
probe $P smoke-o2p-edge "gateway.networking.k8s.io/gateway-name=public-gateway" "$IMAGE"
probes=("$SMOKE_NODE_NS/$NODE" "$A/smoke-o2p" "$A/smoke-o2p-none" "$P/smoke-o2p-edge")
if e2e; then probe $A smoke-o2p-ctl "smoke-role=egress-control" "$IMAGE"; probes+=("$A/smoke-o2p-ctl"); fi
for p in "${probes[@]}"; do k -n "${p%/*}" wait "pod/${p#*/}" --for=condition=Ready --timeout=120s >/dev/null 2>&1; done
sleep "$SETTLE"
br_init

# ---------------------------------------------------------------- helpers
# tcp <ns>/<pod> "<host> <port>": OPEN or CLOSED (busybox nc).
tcp() { k -n "${1%/*}" exec "${1#*/}" -- sh -c "nc -z -w 5 $2 && echo OPEN || echo CLOSED" 2>&1 | tail -1; }

# ---------------------------------------------------------------- AC1 deployment
dep="$(k -n $A get deployment oauth2-proxy -o json 2>/dev/null)"
got="$(python3 -c 'import json, sys
try: d = json.loads(sys.stdin.read())
except Exception: print("missing"); sys.exit()
s = d["spec"]["template"]["spec"]; c = s["containers"]
cs = s.get("initContainers", []) + c
lim = all(r in x.get("resources", {}).get(w, {}) for x in cs for w in ("requests", "limits") for r in ("cpu", "memory"))
sc = c[0].get("securityContext", {})
hard = (s.get("securityContext", {}).get("runAsNonRoot") is True and sc.get("allowPrivilegeEscalation") is False
        and sc.get("readOnlyRootFilesystem") is True and sc.get("capabilities", {}).get("drop") == ["ALL"])
env = {e["name"]: "{name}/{key}".format(**e["valueFrom"]["secretKeyRef"]) for e in c[0].get("env", []) if "valueFrom" in e}
print(len(c), c[0]["image"], d["status"].get("readyReplicas", 0), "limits" if lim else "no-limits", "hardened" if hard else "not-hardened",
      env.get("OAUTH2_PROXY_CLIENT_SECRET"), env.get("OAUTH2_PROXY_COOKIE_SECRET"))' <<<"$dep" 2>&1)"
want="1 $O2P_IMAGE 1 limits hardened oauth2-proxy/client-secret oauth2-proxy/cookie-secret"
if [[ "$got" == "$want" ]]; then ok "#82 AC1 oauth2-proxy runs $O2P_IMAGE in $A, ready, with requests/limits, hardened; secrets from Secret oauth2-proxy"
else bad "#82 AC1 oauth2-proxy runs pinned, ready, limited, hardened, secrets from oauth2-proxy: want '$want', got '$got'"; fi
ARGS="$(k -n $A get deployment oauth2-proxy -o jsonpath='{range .spec.template.spec.containers[0].args[*]}{@}{"\n"}{end}' 2>&1)"
missing=""
for a in --provider=keycloak-oidc --client-id=opencode-web "--oidc-issuer-url=$ISSUER" --code-challenge-method=S256 \
  --cookie-secure=true --cookie-httponly=true --cookie-samesite=lax --cookie-domain=$CODE --cookie-expire=12h \
  --redirect-url=https://$CODE/oauth2/callback; do
  grep -qxF -- "$a" <<<"$ARGS" || missing+=" $a"
done
if [[ -z "$missing" ]]; then ok "#82 AC1 provider keycloak-oidc, issuer $ISSUER, client opencode-web, PKCE S256, cookie Secure/HttpOnly/SameSite=Lax on $CODE, 12h"
else bad "#82 AC1 oauth2-proxy args: missing$missing"; fi

# ---------------------------------------------------------------- AC3 no session: login first
r="$(bc j-anon "https://$CODE/")"
got="$(hp '" ".join([str(st), loc.split("?")[0], q.get("client_id", "-"), q.get("response_type", "-"), q.get("code_challenge_method", "-"),
  "challenge" if len(q.get("code_challenge", "")) >= 43 else "no-challenge", q.get("redirect_uri", "-")])' <<<"$r")"
want="302 $ISSUER/protocol/openid-connect/auth opencode-web code S256 challenge https://$CODE/oauth2/callback"
if [[ "$got" == "$want" ]]; then ok "#82 AC3 GET https://$CODE/ -> 302 to Keycloak's auth endpoint, client_id=opencode-web, PKCE S256 code_challenge"
else bad "#82 AC3 GET / -> 302 to the auth endpoint with client_id and code_challenge: want '$want', got '$got'"; fi
# The CSRF cookie of that redirect already carries the AC1 attributes.
got="$(hp 'cookie_check(r"_oauth2_proxy[^=]*csrf")' <<<"$r")"
if [[ "$got" == ok ]]; then ok "#82 AC1 the login's CSRF cookie is Domain=$CODE, Secure, HttpOnly, SameSite=Lax"
else bad "#82 AC1 the login's CSRF cookie is Domain=$CODE, Secure, HttpOnly, SameSite=Lax: $got"; fi
wrong=""
for p in /api/models /api/config /api/v1/chats/ /api/v1/auths/; do
  r="$(bc j-anon -H "X-Forwarded-Email: $EMAIL" "https://$CODE$p")"
  # oauth2-proxy's API 401 is an empty JSON object; Open WebUI's 401s carry {"detail": ...}.
  [[ "$(hp 'st in (401, 302) and B.strip() in ("", "{}")' <<<"$r")" == True ]] || wrong+=" $p=$(code "$r")"
done
r="$(bc j-anon "https://$CODE/c/some-chat")"
[[ "$(hp 'st == 302 and loc.startswith("'"$ISSUER"'/protocol/openid-connect/auth?")' <<<"$r")" == True ]] || wrong+=" /c/some-chat=$(code "$r")"
if [[ -z "$wrong" ]]; then ok "#82 AC3 without a session, API paths answer 401/302 (even with X-Forwarded-Email), other paths 302 to Keycloak; never Open WebUI content"
else bad "#82 AC3 without a session nothing reaches Open WebUI:$wrong"; fi

# ---------------------------------------------------------------- AC2 route
got="$(k -n $P get httproute public-gateway-code -o jsonpath='{.spec.hostnames} {.spec.rules[0].matches[0].path.value} {.spec.rules[0].backendRefs[0].namespace}/{.spec.rules[0].backendRefs[0].name}:{.spec.rules[0].backendRefs[0].port} {range .status.parents[0].conditions[*]}{.type}={.status} {end}' 2>&1)"
if [[ "$got" == "[\"$CODE\"] / agents/oauth2-proxy:4180 "*"Accepted=True"*"ResolvedRefs=True"* ]]; then
  ok "#82 AC2 HTTPRoute public-gateway-code sends $CODE (all paths) to oauth2-proxy:4180, Accepted, refs resolved"
else bad "#82 AC2 HTTPRoute public-gateway-code sends $CODE / to agents/oauth2-proxy:4180: $got"; fi
missing=""
for a in --upstream=http://open-webui:8080/ --pass-user-headers=true --skip-auth-strip-headers=true; do
  grep -qxF -- "$a" <<<"$ARGS" || missing+=" $a"
done
if [[ -z "$missing" ]]; then ok "#82 AC2 upstream open-webui:8080 with X-Forwarded-Email from the session; client copies stripped"
else bad "#82 AC2 upstream and user headers: missing$missing"; fi

# ---------------------------------------------------------------- AC5 Keycloak in-cluster
missing=""
for a in --skip-oidc-discovery "--login-url=$ISSUER/protocol/openid-connect/auth" "--redeem-url=$KC_SVC/token" "--oidc-jwks-url=$KC_SVC/certs"; do
  grep -qxF -- "$a" <<<"$ARGS" || missing+=" $a"
done
if [[ -z "$missing" ]]; then ok "#82 AC5 token and JWKS from keycloak.identity.svc:8080; issuer and browser login stay on https://$AUTH"
else bad "#82 AC5 in-cluster token/JWKS URLs, public issuer: missing$missing"; fi
# No hairpin: oauth2-proxy's policy can't reach the public entry. Control: the node reaches it.
nodelb="$(k -n $SMOKE_NODE_NS exec $NODE -- sh -c "nc -z -w 5 $LB 443 && echo OPEN || echo CLOSED" 2>&1 | tail -1)"
if [[ -z "$LB" || "$nodelb" != OPEN ]]; then echo "SKIP #82 AC5 oauth2-proxy can't take the public path (control: the node got '$nodelb' from ${LB:-no LB IP}:443)"
elif ! k -n $A exec smoke-o2p -- nslookup "$AUTH" >/dev/null 2>&1; then
  bad "#82 AC5 a pod with oauth2-proxy's policy can't reach the public entry: $AUTH doesn't resolve in the probe, so the check can't run"
elif [[ "$(tcp $A/smoke-o2p "$LB 443")" == CLOSED && "$(tcp $A/smoke-o2p "$AUTH 443")" == CLOSED ]]; then
  ok "#82 AC5 a pod with oauth2-proxy's policy can't reach the public entry ($LB:443, $AUTH:443); the node can"
else bad "#82 AC5 a pod with oauth2-proxy's policy can't reach the public entry: one of $LB:443, $AUTH:443 is open"; fi

# ---------------------------------------------------------------- AC6 NetworkPolicies
kc_ok="$(tcp $A/smoke-o2p "keycloak.identity.svc.cluster.local 8080")"
ow_ok="$(tcp $A/smoke-o2p "open-webui 8080")"
if [[ "$kc_ok" == OPEN && "$ow_ok" == OPEN ]]; then ok "#82 AC6 a pod with oauth2-proxy's labels reaches Keycloak:8080 and Open WebUI:8080"
else bad "#82 AC6 a pod with oauth2-proxy's labels reaches Keycloak ($kc_ok) and Open WebUI ($ow_ok)"; fi
if [[ "$kc_ok" != OPEN ]]; then echo "SKIP #82 AC6 oauth2-proxy's egress is Keycloak and Open WebUI only (control failed)"
else
  open=""
  for t in "lab-gateway.$P.svc.cluster.local 80" "searxng 8080" "otel-collector.observability.svc.cluster.local 4317" \
    "keycloak-postgres.$I.svc.cluster.local 5432" "kubernetes.default.svc 443"; do
    [[ "$(tcp $A/smoke-o2p "$t")" == CLOSED ]] || open+=" ${t// /:}"
  done
  if [[ -z "$open" ]]; then ok "#82 AC6 oauth2-proxy's egress is Keycloak and Open WebUI only (not lab-gateway, SearXNG, the collector, Postgres, the API server)"
  else bad "#82 AC6 oauth2-proxy's egress is Keycloak and Open WebUI only: open$open"; fi
fi
INET='1.1.1.1 443'
nodeok="$(k -n $SMOKE_NODE_NS exec $NODE -- sh -c "nc -z -w 5 $INET && echo OPEN || echo CLOSED" 2>&1 | tail -1)"
if [[ "$nodeok" != OPEN ]]; then
  if strict; then bad "#82 AC6 oauth2-proxy has no internet egress: control: the node can't reach ${INET// /:}"
  else echo "SKIP #82 AC6 oauth2-proxy has no internet egress (control: no direct internet here)"; fi
elif [[ "$(tcp $A/smoke-o2p "$INET")" == CLOSED ]]; then ok "#82 AC6 oauth2-proxy has no internet egress (the node reaches ${INET// /:}, it can't)"
else bad "#82 AC6 oauth2-proxy has no internet egress: reached ${INET// /:}"; fi
# Ingress. Control: a pod with the public-gateway proxy's label connects.
edge="$(tcp $P/smoke-o2p-edge "oauth2-proxy.$A.svc.cluster.local 4180")"
if [[ "$edge" == OPEN ]]; then ok "#82 AC6 the public-gateway proxy reaches oauth2-proxy:4180"
else bad "#82 AC6 the public-gateway proxy reaches oauth2-proxy:4180: $edge"; fi
if [[ "$edge" != OPEN ]]; then echo "SKIP #82 AC6 an unlabelled probe can't reach oauth2-proxy (control failed)"
else
  if [[ "$(tcp $A/smoke-o2p-none "oauth2-proxy 4180")" == CLOSED ]]; then ok "#82 AC6 an unlabelled probe can't reach oauth2-proxy (the proxy can)"
  else bad "#82 AC6 an unlabelled probe can't reach oauth2-proxy: open"; fi
  # e2e: this probe's own egress allows oauth2-proxy, so CLOSED is oauth2-proxy's ingress rule.
  if ! e2e; then echo "SKIP #82 AC6 oauth2-proxy's ingress rejects a pod whose egress allows it (e2e helper policy)"
  elif [[ "$(tcp $A/smoke-o2p-ctl "oauth2-proxy 4180")" == CLOSED ]]; then ok "#82 AC6 oauth2-proxy's ingress rejects an unlabelled pod whose egress allows it"
  else bad "#82 AC6 oauth2-proxy's ingress rejects an unlabelled pod whose egress allows it: open"; fi
fi

# ---------------------------------------------------------------- AC4 full login (e2e)
if ! e2e; then
  echo "SKIP #82 AC4 full login with TOTP enrolment, chat, wrong TOTP (e2e only; on the VM: Verify issue)"
  echo "SKIP #82 AC1 the session cookie's attributes and lifetime (needs the AC4 login)"
  exit $fail
fi
PW="Smoke-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')-82"
logged_in=0
if [[ "$(br_user create "$USER82" "$EMAIL" "$PW")" != created ]]; then bad "#82 AC4 create the throwaway user $USER82 in lab-admin: failed"
else
  USER_CREATED=1
  br_login j-user "$USER82" "$PW"
  r="$BR_R" cb="$BR_CB" secret="$BR_SECRET" step="$BR_STEP"
  if [[ "$step" == home ]]; then
    logged_in=1
    ok "#82 AC4 a new lab-admin user logs in (password), enrols TOTP from the page's secret and lands on Open WebUI"
  else bad "#82 AC4 login + TOTP enrolment lands on Open WebUI: stopped after step '$step': $(brief "$r")"; fi
fi
if ((logged_in)); then
  got="$(hp 'cookie_check(r"_oauth2_proxy(_\d+)?=", 43200)' <<<"$cb")"
  if [[ "$got" == ok ]]; then ok "#82 AC1 the session cookie is Domain=$CODE, Secure, HttpOnly, SameSite=Lax, lifetime <= 12 h"
  else bad "#82 AC1 the session cookie is Domain=$CODE, Secure, HttpOnly, SameSite=Lax, <= 12 h: $got"; fi
  ok "#82 AC5 the login redeemed its code at Keycloak's Service (no route from oauth2-proxy to the public entry, see above)"
else
  echo "SKIP #82 AC1 the session cookie's attributes and lifetime (no login)"
fi
# Wrong TOTP: the enrolled user, right password, wrong code. Control: the enrolment login worked.
if ((logged_in == 0)); then echo "SKIP #82 AC4 a wrong TOTP gets no session (control: the login failed)"
else
  newjar j-wrong
  step="start"; r="$(follow j-wrong "$(bc j-wrong "https://$CODE/")")"
  [[ "$(hp 'form("password") is not None' <<<"$r")" == True ]] && {
    step="password"; r="$(follow j-wrong "$(submit j-wrong password "$r" "username=$USER82" "password=$PW")")"; }
  if [[ "$step" == password && "$(hp 'form("otp") is not None' <<<"$r")" == True ]]; then
    good="$(totp "$secret")"
    r="$(follow j-wrong "$(submit j-wrong otp "$r" "otp=$(printf '%06d' $(((10#$good + 500000) % 1000000)))")")"
    after="$(bc j-wrong "https://$CODE/")"
    if [[ "$(hp 'st == 200 and form("otp") is not None and not loc' <<<"$r")" == True &&
      "$(hp 'st == 302 and loc.startswith("'"$ISSUER"'/")' <<<"$after")" == True ]]; then
      ok "#82 AC4 a wrong TOTP stays on Keycloak's OTP page; no session ($CODE still redirects to login)"
    else bad "#82 AC4 a wrong TOTP gets no session: OTP answer $(brief "$r"), then / $(brief "$after")"; fi
  else bad "#82 AC4 a wrong TOTP gets no session: no OTP page after the password: $(brief "$r")"; fi
fi

# ---------------------------------------------------------------- #141 Flux applies it
# shellcheck source=scripts/lib/flux.sh
source ../../scripts/lib/flux.sh
FK=oauth2-proxy
# AC2: install.sh's waits are the Kustomization's (dependsOn and the wait shape are flux_ready's,
# #138): wait: true over the Deployment, and the route's ResolvedRefs, which kstatus can't read.
got="$(k -n flux-system get kustomization $FK -o json 2>/dev/null | python3 -c 'import json, sys
d = json.load(sys.stdin); s = d["spec"]
ids = {e["id"] for e in d.get("status", {}).get("inventory", {}).get("entries", [])}
miss = [n for n in ("agents_oauth2-proxy_apps_Deployment", "platform_public-gateway-code_gateway.networking.k8s.io_HTTPRoute") if n not in ids]
ex = {e["kind"]: e.get("current", "") for e in s.get("healthCheckExprs") or []}
if "'"'"'ResolvedRefs'"'"'" not in ex.get("HTTPRoute", ""): miss.append("HTTPRoute ResolvedRefs expression")
if s.get("wait") is not True: miss.append("wait: true")
print("ok" if not miss else "missing: " + " ".join(miss))' 2>&1)"
if [[ "$got" == ok ]]; then ok "#141 AC2 Kustomization $FK waits for Deployment oauth2-proxy and HTTPRoute public-gateway-code ResolvedRefs"
else bad "#141 AC2 Kustomization $FK waits for the Deployment and the route's ResolvedRefs: $got"; fi
# AC4: Flux applies whatever the Secret: the preflight is a smoke check with its own message, and
# still fails (pointing to #78) where the Secret isn't.
if ! secrets_readable agents; then echo "SKIP #141 AC4 the owner's Secrets and check-secret*.sh ($SMOKE_NO_SECRETS)"
else
  if out="$(./check-secret.sh agents 2>&1)"; then ok "#141 AC4 the owner's Secret is present in agents ($out)"
  else bad "#141 AC4 the owner's Secret is present in agents: $out"; fi
  if out="$(./check-secret.sh tools 2>&1)"; then bad "#141 AC4 check-secret.sh fails without the Secret: passed in tools"
  elif ! grep -q '#78' <<<"$out"; then bad "#141 AC4 check-secret.sh fails without the Secret: message doesn't point to #78: $out"
  else ok "#141 AC4 check-secret.sh fails without the Secret and points to #78 (control: agents)"; fi
fi
flux_ready platform/oauth2-proxy || fail=1

exit $fail
