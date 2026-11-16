#!/usr/bin/env bash
# VM verify agent (#142, ADR 0021). bootstrap-vm.sh installs it root-owned as
# /usr/local/lib/ai-platform-lab/verify; lab-verify.timer runs it every minute as user labverify.
# It only calls out (the cluster API on 127.0.0.1, source-controller, api.github.com):
#   1. GitRepository lab is at a commit not verified yet (state file) -> status vm-smoke `pending`.
#   2. Every Kustomization and HelmRelease Ready at that commit? If not, exit and look again next
#      minute; still not Ready 15 min after the commit was first seen -> `failure` + issue.
#   3. Fetch Flux's artifact of that commit from source-controller (sha256 checked against the
#      GitRepository status), run every smoke.sh in dependency order as lab-smoke (LAB_ENV=vm) within
#      the run budget -> `success`, or `failure` naming the first failed component + issue.
# Issue `fix: VM smoke failed on <sha7>` (or a comment on it): the not-Ready Flux objects, the failed
# smoke's tail and inspect output (lab-inspector) for its namespaces, scanned by gitleaks first.
# The token (commit statuses + issues, this repo only) is read from VERIFY_TOKEN_FILE only when there
# is something to report, and reaches curl on stdin, never on a command line or in a log.
#
# Env (tests override): VERIFY_HOME, VERIFY_TOKEN_FILE, GITHUB_API, GITHUB_REPO, VERIFY_READY_TIMEOUT,
#   VERIFY_BUDGET (seconds for one run), VERIFY_ARTIFACT_HOST (host:port of source-controller),
#   SMOKE_LOCK (shared with deploy.sh, so the two never run the smokes at the same time).
set -euo pipefail

VERIFY_HOME="${VERIFY_HOME:-/var/lib/lab-verify}"
TOKEN_FILE="${VERIFY_TOKEN_FILE:-/etc/ai-platform-lab/verify-token}"
GITHUB_API="${GITHUB_API:-https://api.github.com}"
GITHUB_REPO="${GITHUB_REPO:-xmunozdev/ai-platform-lab}"
READY_TIMEOUT="${VERIFY_READY_TIMEOUT:-900}"
BUDGET="${VERIFY_BUDGET:-840}" # 14 min: the unit's TimeoutStartSec is 15 min
STATE="$VERIFY_HOME/state"
SMOKE_LOCK="${SMOKE_LOCK:-/var/lib/ai-platform-lab-smoke.lock}"
CONTEXT=vm-smoke
INSPECT_NS="platform identity tools agents observability cert-manager flux-system"
export KUBECONFIG="$VERIFY_HOME/.kube/smoke" KUBE_CONTEXT=lab LAB_ENV=vm
export PATH="$VERIFY_HOME/bin:$PATH"

log() { echo "verify: $*"; }
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }

# One run at a time; a run that finds the lock taken leaves at once.
exec 9>"$VERIFY_HOME/lock"
flock -n 9 || exit 0

verified="" pending="" since=0
# shellcheck disable=SC1090 # written by save_state below: three plain assignments
[[ -f "$STATE" ]] && source <(grep -E '^(verified|pending|since)=[0-9a-f]*$' "$STATE")
save_state() { printf 'verified=%s\npending=%s\nsince=%s\n' "$verified" "$pending" "$since" >"$STATE.tmp" && mv "$STATE.tmp" "$STATE"; }

read -r rev digest url < <(k -n flux-system get gitrepository lab \
  -o jsonpath='{.status.artifact.revision} {.status.artifact.digest} {.status.artifact.url}{"\n"}' 2>/dev/null || echo "")
sha="${rev##*:}"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { log "GitRepository lab has no artifact revision yet ('${rev:-}')"; exit 0; }
[[ "$sha" == "$verified" ]] && exit 0

# ---------------------------------------------------------------- GitHub
TOKEN=""
token() {
  [[ -n "$TOKEN" ]] && return 0
  [[ -r "$TOKEN_FILE" ]] || { log "token file $TOKEN_FILE is missing or unreadable (owner step, deploy/README.md)"; exit 1; }
  TOKEN="$(tr -d ' \r\n' <"$TOKEN_FILE")"
}
# gh <method> <path> [json-body-file]: prints the response body; fails on HTTP >= 300.
gh() {
  local out code args=(-sS -m 30 -X "$1" -H 'Accept: application/vnd.github+json'
    -H 'X-GitHub-Api-Version: 2022-11-28' -w '\n%{http_code}')
  [[ -n "${3:-}" ]] && args+=(-H 'Content-Type: application/json' --data-binary "@$3")
  [[ "$1" == GET ]] && args+=(--retry 2) # never retry a POST: a retried issue would be a duplicate
  token
  out="$(curl "${args[@]}" -K - "$GITHUB_API$2" <<<"header = \"Authorization: Bearer $TOKEN\"")" || { log "GitHub $1 $2: curl failed"; return 1; }
  code="${out##*$'\n'}"
  ((code < 300)) || { log "GitHub $1 $2: HTTP $code"; return 1; }
  printf '%s' "${out%$'\n'*}"
}
json() { python3 -c 'import json, sys; print(json.dumps(dict(zip(sys.argv[1::2], sys.argv[2::2]))))' "$@"; }
status() { # sha state description
  json state "$2" context "$CONTEXT" description "${3:0:139}" >"$work/status.json"
  gh POST "/repos/$GITHUB_REPO/statuses/$1" "$work/status.json" >/dev/null
  log "status $CONTEXT $2 on ${1:0:7}: $3"
}

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if [[ "$sha" != "$pending" ]]; then
  [[ -n "$pending" ]] && status "$pending" error "not verified: main moved on to ${sha:0:7} first" || true
  status "$sha" pending "waiting for Flux to be Ready at ${sha:0:7}"
  pending="$sha" since="$(date +%s)" # saved only once pending is posted, so a failed post is retried
  save_state
fi
waited=$(($(date +%s) - since))

# ---------------------------------------------------------------- Flux readiness
# Prints one line per Kustomization/HelmRelease that isn't Ready at $rev (nothing when all are).
not_ready() {
  k get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases.helm.toolkit.fluxcd.io -A -o json |
    python3 -c 'import json, sys
rev = sys.argv[1]
for o in json.load(sys.stdin)["items"]:
    m, s, st = o["metadata"], o.get("spec", {}), o.get("status", {})
    ready = next((c for c in st.get("conditions", []) if c["type"] == "Ready"), {})
    why = []
    if s.get("suspend"): why.append("suspended")
    if ready.get("status") != "True": why.append("Ready=" + ready.get("status", "Unknown"))
    if st.get("observedGeneration") != m.get("generation"): why.append("generation not observed")
    if o["kind"] == "Kustomization" and s.get("sourceRef", {}).get("name") == "lab" and st.get("lastAppliedRevision") != rev:
        why.append("at " + (st.get("lastAppliedRevision") or "nothing"))
    if why:
        print("%s/%s/%s: %s: %s" % (o["kind"], m["namespace"], m["name"], ", ".join(why), ready.get("message", "")[:300]))' "$rev"
}
if ! nr="$(not_ready 2>&1)"; then log "cannot read Flux objects: $(tail -1 <<<"$nr")"; exit 1; fi

# ---------------------------------------------------------------- report
# Namespaces (lab ones only) of what Kustomization $1 applied, HelmReleases' targets included.
namespaces_of() {
  k -n flux-system get kustomization "$1" -o json 2>/dev/null | python3 -c 'import json, subprocess, sys
ns = set()
for e in json.load(sys.stdin).get("status", {}).get("inventory", {}).get("entries", []):
    n, name, group, kind = e["id"].split("_")
    if n: ns.add(n)
    if kind == "HelmRelease":
        r = subprocess.run(["kubectl", "--context", sys.argv[1], "-n", n, "get", "helmrelease", name,
            "-o", "jsonpath={.spec.targetNamespace}"], capture_output=True, text=True)
        if r.stdout: ns.add(r.stdout)
print(" ".join(x for x in sys.argv[2].split() if x in ns))' "$KUBE_CONTEXT" "$INSPECT_NS" || true
}
# The Inspect workflow's view of one namespace, as lab-inspector (same as deploy/ssh-entry.sh inspect).
inspect() {
  local ns="$1" ki=(kubectl --kubeconfig "$VERIFY_HOME/.kube/inspector" -n "$1")
  echo "== pods ($ns)"; "${ki[@]}" get pods -o wide 2>&1
  echo; echo "== warning events ($ns)"
  "${ki[@]}" get events --field-selector type=Warning --sort-by=.lastTimestamp 2>&1 | tail -30
  "${ki[@]}" get pods --no-headers 2>/dev/null |
    awk '{split($2, r, "/")} $3 == "Completed" {next} $3 != "Running" || r[1] != r[2] {print $1}' | head -5 |
    while read -r pod; do
      echo; echo "== describe $pod"; "${ki[@]}" describe pod "$pod" 2>&1 | sed -n '/^Containers:/,$p' | head -80
      echo; echo "== logs $pod (last 60 lines per container)"
      "${ki[@]}" logs "$pod" --all-containers --tail=60 2>&1 || true
    done
}
# fail <description> <body-file>: status failure, then open the issue or comment on it.
fail() {
  local title="fix: VM smoke failed on ${sha:0:7}" n
  status "$sha" failure "$1"
  if ! gitleaks stdin --no-banner --redact --exit-code 1 <"$2" >/dev/null 2>&1; then
    log "gitleaks flagged the report (or could not run): withheld"
    printf '%s\n\n%s\n' "$(head -3 "$2")" "The rest of this report was withheld: gitleaks flagged a possible secret in it (or could not run). Run Actions → Inspect for the namespaces involved." >"$2"
  fi
  if (($(wc -c <"$2") > 60000)); then # GitHub refuses bodies over 65536 characters
    { head -c 60000 "$2"; printf '\n```\n\n(truncated at 60000 characters)\n'; } >"$2.cut" && mv "$2.cut" "$2"
  fi
  n="$(gh GET "/repos/$GITHUB_REPO/issues?state=open&labels=bug&per_page=100" |
    python3 -c 'import json, sys; print(next((str(i["number"]) for i in json.load(sys.stdin) if i["title"] == sys.argv[1]), ""))' "$title")"
  if [[ -n "$n" ]]; then
    python3 -c 'import json, sys; print(json.dumps({"body": open(sys.argv[1]).read()}))' "$2" >"$work/issue.json"
    gh POST "/repos/$GITHUB_REPO/issues/$n/comments" "$work/issue.json" >/dev/null && log "commented on issue #$n"
  else
    python3 -c 'import json, sys; print(json.dumps({"title": sys.argv[2], "body": open(sys.argv[1]).read(),
      "labels": ["bug", "ready", "priority:high"]}))' "$2" "$title" >"$work/issue.json"
    n="$(gh POST "/repos/$GITHUB_REPO/issues" "$work/issue.json" | python3 -c 'import json, sys; print(json.load(sys.stdin)["number"])')"
    log "opened issue #$n"
  fi
}
done_with() { verified="$sha" pending="" since=0; save_state; }

# A red is final for this commit: state first, so a failing report never re-runs the smokes.
if [[ -n "$nr" ]]; then
  ((waited < READY_TIMEOUT)) && exit 0
  {
    echo "The VM verify agent (deploy/verify.sh) found Flux not Ready at \`$rev\` after ${waited}s; no smoke ran."
    echo; echo "### Flux objects not Ready"; echo '```'; echo "$nr"; echo '```'
    for ks in $(sed -n 's|^Kustomization/flux-system/\([^:]*\):.*|\1|p' <<<"$nr" | head -3); do
      for ns in $(namespaces_of "$ks"); do echo; echo "### Inspect: $ns"; echo '```'; inspect "$ns"; echo '```'; done
    done
  } >"$work/body.md"
  done_with
  fail "Flux not Ready at ${sha:0:7} after ${waited}s: $(head -1 <<<"$nr" | cut -d: -f1)" "$work/body.md"
  exit 0
fi

# ---------------------------------------------------------------- smoke
host="${VERIFY_ARTIFACT_HOST:-$(k -n flux-system get service source-controller -o jsonpath='{.spec.clusterIP}')}"
path="/${url#*://*/}"
# fetch_failed <why>: retry next minute; red once the commit has waited READY_TIMEOUT.
fetch_failed() {
  log "$1; retrying next minute"
  ((waited < READY_TIMEOUT)) && exit 1
  printf 'The VM verify agent (deploy/verify.sh) could not get the tree of %s after %ss: %s\n' "\`$rev\`" "$waited" "$1" >"$work/body.md"
  done_with; fail "no smoke: $1" "$work/body.md"; exit 0
}
curl -fsS --noproxy '*' -m 120 -o "$work/artifact.tgz" "http://$host$path" || fetch_failed "cannot fetch the artifact from source-controller"
got="sha256:$(sha256sum "$work/artifact.tgz" | cut -d' ' -f1)"
[[ "$got" == "$digest" ]] || fetch_failed "artifact digest $got is not the GitRepository's $digest"
mkdir "$work/tree" && tar -xzf "$work/artifact.tgz" --no-same-owner -C "$work/tree"
find "$work/tree" -name '*.sh' -exec chmod +x {} + # the artifact may not keep file modes
cd "$work/tree"
INSTALL_ONLY="kubectl helm gitleaks" BIN_DIR="$VERIFY_HOME/bin" scripts/install-tools.sh >/dev/null ||
  fetch_failed "installing the pinned kubectl/helm/gitleaks failed"
if [[ -r "$SMOKE_LOCK" ]]; then # deploy.sh holds it while it smokes (until #146 removes Deploy)
  exec 8<"$SMOKE_LOCK"
  flock -n 8 || { log "deploy.sh is running the smokes; next minute"; exit 0; }
fi
# shellcheck source=scripts/lib/components.sh
source scripts/lib/components.sh
# shellcheck disable=SC2046 # one component path per word
mapfile -t order < <(flux_order $(list_components | grep -v '^scripts/tests/'))
export LAB_REVISION="$sha" LAB_FLUX_REV="$rev"
log "smoke ${sha:0:7}: ${order[*]}"
first="" failed=()
for c in "${order[@]}"; do
  left=$((BUDGET - SECONDS))
  if ((left <= 0)); then failed+=("$c (not run: budget used)"); first="${first:-$c}"; continue; fi
  t=$SECONDS
  if timeout --kill-after=10 "$left" "./$c/smoke.sh" >"$work/smoke-${c//\//_}.log" 2>&1; then
    log "ok $c ($((SECONDS - t))s)"
  else
    log "FAIL $c ($((SECONDS - t))s)"; failed+=("$c"); first="${first:-$c}"
  fi
done
if [[ -z "$first" ]]; then
  done_with
  status "$sha" success "all ${#order[@]} components passed their smoke checks"
  exit 0
fi
{
  echo "The VM verify agent (deploy/verify.sh) ran the smoke checks of \`$rev\` as lab-smoke: ${#failed[@]} of ${#order[@]} failed."
  echo; printf -- '- %s\n' "${failed[@]}"
  echo; echo "### Flux objects not Ready"; echo '```'; { not_ready 2>&1 || true; } | grep . || echo "(none)"; echo '```'
  echo; echo "### Smoke output: $first (last 80 lines)"; echo '```'
  tail -80 "$work/smoke-${first//\//_}.log" 2>/dev/null || echo "(not run: budget used)"; echo '```'
  fk="${first#platform/}"
  for ns in $(namespaces_of "${fk//\//-}"); do
    echo; echo "### Inspect: $ns"; echo '```'; inspect "$ns"; echo '```'
  done
} >"$work/body.md"
done_with
fail "$first failed its smoke checks on ${sha:0:7}" "$work/body.md"
