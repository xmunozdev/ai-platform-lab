# shellcheck shell=bash
# Shared by smoke.sh files (#142). The same smokes run as the deploy identity (e2e, Deploy) and as
# lab-smoke (the VM verify agent: no Secrets, probe pods only in the lab namespaces and lab-smoke).
# Needs KUBE_CONTEXT.
# shellcheck disable=SC2034 # the variables are used by the smokes that source this file

# Probes that need the node's network ("on the VM") run here: PSA privileged, but VAP
# lab-smoke-probes admits only hostNetwork with the restricted settings below (infra/k3s).
SMOKE_NODE_NS=lab-smoke
# Pod-level JSON fragment every probe there needs; its containers use the smokes' usual
# restricted securityContext (non-root uid 65534, no privilege escalation, drop ALL).
SMOKE_NODE_POD='"automountServiceAccountToken":false'
SMOKE_LAB_SA=system:serviceaccount:kube-system:lab-smoke

# True when this identity may read Secrets in namespace $1. lab-smoke may not: Secret-value checks
# then print SKIP with $SMOKE_NO_SECRETS (Flux and the consumers' readiness cover the Secrets).
secrets_readable() { [[ "$(kubectl --context "$KUBE_CONTEXT" auth can-i get secrets -n "$1" 2>/dev/null)" == yes ]]; }
SMOKE_NO_SECRETS="this identity (VM verify, lab-smoke) can't read Secrets; readiness of their consumers covers them"

# can_as <user> <verb> <resource> <namespace|""> [group [subresource]]: "yes" or "no", as
# `kubectl auth can-i --as`, but through a SubjectAccessReview, which needs no impersonation.
can_as() {
  local user="$1" verb="$2" res="$3" ns="${4:-}" group="${5:-}" sub="${6:-}" out groups
  groups='"system:authenticated"'
  [[ "$user" == system:serviceaccount:* ]] &&
    groups+=',"system:serviceaccounts","system:serviceaccounts:'"$(cut -d: -f3 <<<"$user")"'"'
  out="$(printf '{"apiVersion":"authorization.k8s.io/v1","kind":"SubjectAccessReview","spec":{"user":"%s","groups":[%s],"resourceAttributes":{"verb":"%s","resource":"%s","group":"%s","namespace":"%s","subresource":"%s"}}}' \
    "$user" "$groups" "$verb" "$res" "$group" "$ns" "$sub" |
    kubectl --context "$KUBE_CONTEXT" create -f - -o jsonpath='{.status.allowed}' 2>&1)"
  case "$out" in true) echo yes ;; false | "") echo no ;; *) echo "error: $out" ;; esac
}

# The user this smoke runs as (SelfSubjectReview, allowed for everyone).
smoke_whoami() { kubectl --context "$KUBE_CONTEXT" auth whoami -o jsonpath='{.status.userInfo.username}' 2>/dev/null; }

# kubectl as lab-smoke: impersonated when the smoke runs as an admin (e2e, Deploy), itself on the VM.
as_lab() {
  if [[ "$(smoke_whoami)" == "$SMOKE_LAB_SA" ]]; then kubectl --context "$KUBE_CONTEXT" "$@"
  else kubectl --context "$KUBE_CONTEXT" --as="$SMOKE_LAB_SA" "$@"; fi
}

# Helm keeps releases in Secrets, which lab-smoke can't read. helm_list <ns> <release> prints what
# `helm list -o json` would, from helm-controller's record (HelmRelease status.history) instead.
# Checks of `helm get values/manifest` SKIP with $SMOKE_NO_HELM (e2e runs them; Flux applies Git).
SMOKE_NO_HELM="this identity (VM verify, lab-smoke) can't read Helm's release Secrets; e2e checks them"
helm_list() {
  if secrets_readable "$1"; then helm --kube-context "$KUBE_CONTEXT" -n "$1" list --filter "^$2\$" -o json 2>&1; return; fi
  kubectl --context "$KUBE_CONTEXT" get helmreleases.helm.toolkit.fluxcd.io -A -o json 2>&1 | python3 -c 'import json, sys
ns, rel = sys.argv[1:3]
out = []
for o in json.load(sys.stdin)["items"]:
    s = o["spec"]
    if s.get("releaseName", o["metadata"]["name"]) == rel and s.get("targetNamespace", o["metadata"]["namespace"]) == ns:
        h = (o.get("status", {}).get("history") or [{}])[0]
        out.append({"name": rel, "namespace": ns, "chart": "%s-%s" % (h.get("chartName"), h.get("chartVersion")), "status": h.get("status")})
print(json.dumps(out, separators=(",", ":")))' "$1" "$2"
}

# PR and local e2e runs skip the slow, wait-based checks; `scripts/e2e.sh --all` (nightly) exports
# SMOKE_FULL=1. Gate a check with smoke_full only when it waits for minutes and isn't the only
# proof of a security boundary; print one `SKIP <what> (nightly: SMOKE_FULL=1)` line otherwise.
smoke_full() { [[ "${SMOKE_FULL:-}" == 1 ]]; }
