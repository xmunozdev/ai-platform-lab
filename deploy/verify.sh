#!/usr/bin/env bash
# VM verify agent (ADR 0021). bootstrap-vm.sh installs it root-owned as
# /usr/local/lib/ai-platform-lab/verify; lab-verify.timer runs it every minute as user labverify.
# It only calls out (the cluster API on 127.0.0.1, source-controller, api.github.com):
#   1. GitRepository lab is at a commit not verified yet (state file) -> status vm-smoke `pending`.
#   2. Every Kustomization and HelmRelease Ready at that commit? If not, exit and look again next
#      minute; still not Ready 15 min after the commit was first seen -> `failure` + issue.
#   3. Fetch Flux's artifact of that commit from source-controller (sha256 checked against the
#      GitRepository status) and install the pinned kubectl and gitleaks from it -> `success`.
#   4. Keep that tree as VERIFY_TREES/releases/<sha> and point VERIFY_TREES/current at it (the
#      owner re-runs current/deploy/bootstrap-vm.sh from there); keep the 5 newest trees.
# With no new commit it looks at the backups once an hour: a stale one gets an issue (check_backups).
# It runs no smoke.py: smokes run on k3d only; `vm-smoke` means Flux is Ready at the commit (ADR 0022).
# Issue `fix: VM smoke failed on <sha7>` (or a comment on it): the not-Ready Flux objects and inspect
# output (lab-inspector) for their namespaces, scanned by gitleaks first.
# A commit is saved as verified only after its report is posted: a failed POST is retried next minute.
# The token (commit statuses + issues, this repo only) is read from VERIFY_TOKEN_FILE only when there
# is something to report, and reaches curl on stdin, never on a command line or in a log.
#
# Env (tests override): VERIFY_HOME, VERIFY_TOKEN_FILE, GITHUB_API, GITHUB_REPO, VERIFY_READY_TIMEOUT,
#   VERIFY_BACKUP_MAX_AGE, VERIFY_ARTIFACT_HOST (host:port of source-controller), VERIFY_TREES.
set -euo pipefail
# No `| head`: systemd runs services with SIGPIPE ignored, so a writer cut off by head fails
# (EPIPE) and pipefail stops the agent. Filters that read all their input (awk) instead.

VERIFY_HOME="${VERIFY_HOME:-/var/lib/lab-verify}"
TOKEN_FILE="${VERIFY_TOKEN_FILE:-/etc/ai-platform-lab/verify-token}"
GITHUB_API="${GITHUB_API:-https://api.github.com}"
GITHUB_REPO="${GITHUB_REPO:-xmunozdev/ai-platform-lab}"
READY_TIMEOUT="${VERIFY_READY_TIMEOUT:-900}"
BACKUP_MAX_AGE="${VERIFY_BACKUP_MAX_AGE:-108000}" # 30 h: a nightly run, late
TREES="${VERIFY_TREES:-/srv/ai-platform-lab}"
STATE="$VERIFY_HOME/state"
CONTEXT=vm-smoke
INSPECT_NS="platform identity tools agents observability cert-manager flux-system"
export KUBECONFIG="$VERIFY_HOME/.kube/smoke" KUBE_CONTEXT=lab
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
  gh POST "/repos/$GITHUB_REPO/statuses/$1" "$work/status.json" >/dev/null || return 1
  log "status $CONTEXT $2 on ${1:0:7}: $3"
}

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
# A read-only view of one namespace, as lab-inspector (never Secrets).
inspect() {
  local ns="$1" ki=(kubectl --kubeconfig "$VERIFY_HOME/.kube/inspector" -n "$1")
  echo "== pods ($ns)"; "${ki[@]}" get pods -o wide 2>&1
  echo; echo "== warning events ($ns)"
  "${ki[@]}" get events --field-selector type=Warning --sort-by=.lastTimestamp 2>&1 | tail -30
  # Up to 5 pods: the 2 newest failed ones first (a failed Job's pod is often the cause), then any
  # other pod not Running and ready.
  { "${ki[@]}" get pods --field-selector=status.phase=Failed --sort-by=.metadata.creationTimestamp \
      --no-headers -o custom-columns=:metadata.name 2>/dev/null | awk '{l[NR] = $0} END {for (i = NR; i > 0 && i > NR - 2; i--) print l[i]}' || true
    "${ki[@]}" get pods --no-headers 2>/dev/null |
      awk '{split($2, r, "/")} $3 == "Completed" {next} $3 != "Running" || r[1] != r[2] {print $1}' || true
  } | awk 'NF && !seen[$1]++ && n++ < 5' |
    while read -r pod; do
      echo; echo "== describe $pod"; "${ki[@]}" describe pod "$pod" 2>&1 | awk '/^Containers:/ {f = 1} f && n++ < 80'
      echo; echo "== logs $pod (last 60 lines per container)"
      "${ki[@]}" logs "$pod" --all-containers --tail=60 2>&1 || true
    done
}
# Makes report $1 fit to publish: withheld if gitleaks flags it, cut to GitHub's size.
publishable() {
  if ! gitleaks stdin --no-banner --redact --exit-code 1 <"$1" >/dev/null 2>&1; then
    log "gitleaks flagged the report (or could not run): withheld"
    printf '%s\n\n%s\n' "$(head -3 "$1")" "The rest of this report was withheld: gitleaks flagged a possible secret in it (or could not run). Inspect the namespaces involved with kubectl over the SSH tunnel." >"$1"
  fi
  if (($(wc -c <"$1") > 60000)); then # GitHub refuses bodies over 65536 characters
    { head -c 60000 "$1"; printf '\n```\n\n(truncated at 60000 characters)\n'; } >"$1.cut" && mv "$1.cut" "$1"
  fi
}
open_issue() { # <title>: the number of the open issue with it, or nothing
  gh GET "/repos/$GITHUB_REPO/issues?state=open&labels=bug&per_page=100" |
    python3 -c 'import json, sys; print(next((str(i["number"]) for i in json.load(sys.stdin) if i["title"] == sys.argv[1]), ""))' "$1"
}
create_issue() { # <title> <body-file>
  local n
  python3 -c 'import json, sys; print(json.dumps({"title": sys.argv[2], "body": open(sys.argv[1]).read(),
    "labels": ["bug", "ready", "priority:high"]}))' "$2" "$1" >"$work/issue.json"
  n="$(gh POST "/repos/$GITHUB_REPO/issues" "$work/issue.json" | python3 -c 'import json, sys; print(json.load(sys.stdin)["number"])')" ||
    return 1
  log "opened issue #$n"
}

# ---------------------------------------------------------------- backups
# Once an hour while there is no new commit: a CronJob labelled lab.ai/backup=true whose last success (or, before
# the first, its creation) is over BACKUP_MAX_AGE old gets one issue; an open one is left as it is, and one closed
# within that time too: the fix waits for its first night. Stale means at two looks in a row and not
# running: after a night with the VM off, Kubernetes first makes up for the missed run.
# "<namespace> <name> <hours>" per stale one.
stale_backups() {
  k get cronjobs.batch -A -l lab.ai/backup=true -o json | python3 -c 'import datetime, json, sys
now = datetime.datetime.now(datetime.timezone.utc)
for o in json.load(sys.stdin)["items"]:
    if o.get("status", {}).get("active"):
        continue
    last = o.get("status", {}).get("lastSuccessfulTime") or o["metadata"]["creationTimestamp"]
    age = (now - datetime.datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
    if age > int(sys.argv[1]):
        print(o["metadata"]["namespace"], o["metadata"]["name"], int(age // 3600))' "$BACKUP_MAX_AGE"
}
just_closed() { # <title>: the number of an issue with it closed within BACKUP_MAX_AGE, or nothing
  local since
  since="$(date -u -d "-$BACKUP_MAX_AGE seconds" +%Y-%m-%dT%H:%M:%SZ)"
  gh GET "/repos/$GITHUB_REPO/issues?state=closed&labels=bug&since=$since&per_page=100" |
    python3 -c 'import json, sys
print(next((str(i["number"]) for i in json.load(sys.stdin) if i["title"] == sys.argv[1] and (i.get("closed_at") or "") >= sys.argv[2]), ""))' "$1" "$since"
}
backup_logs() { # <namespace> <name>: of the CronJob's own pods, labelled app=<name>
  local ki=(kubectl --kubeconfig "$VERIFY_HOME/.kube/inspector" -n "$1")
  "${ki[@]}" get pods -l "app=$2" -o wide 2>&1 || true
  "${ki[@]}" get events --field-selector type=Warning --sort-by=.lastTimestamp 2>&1 | grep -F -- "$2" | tail -10 || true
  "${ki[@]}" logs -l "app=$2" --all-containers --prefix --tail=30 2>&1 || true
}
check_backups() {
  local ns name hours title n stale before
  stale="$(stale_backups)" || return 1
  before="$(cat "$VERIFY_HOME/backups-stale" 2>/dev/null || true)"
  while read -r ns name hours; do
    if [[ -z "$ns" ]] || ! grep -qxF "$ns $name" <<<"$before"; then continue; fi
    title="fix: backup $ns/$name is stale"
    n="$(open_issue "$title")" || return 1
    [[ -n "$n" ]] || n="$(just_closed "$title")" || return 1
    [[ -z "$n" ]] || continue
    {
      echo "The VM verify agent (deploy/verify.sh): CronJob \`$name\` in \`$ns\` hasn't succeeded for ${hours}h."
      echo; echo "### Its pods"; echo '```'; backup_logs "$ns" "$name"; echo '```'
    } >"$work/backup.md"
    publishable "$work/backup.md"
    create_issue "$title" "$work/backup.md" || return 1
  done <<<"$stale"
  cut -d' ' -f1,2 <<<"$stale" >"$VERIFY_HOME/backups-stale"
}
if [[ "$sha" == "$verified" ]]; then
  checked="$(cat "$VERIFY_HOME/backups-checked" 2>/dev/null || true)"
  [[ "$checked" =~ ^[0-9]+$ ]] || checked=0
  (($(date +%s) - checked >= 3600)) || exit 0
  check_backups || { log "backups not checked; retrying next minute"; exit 1; }
  date +%s >"$VERIFY_HOME/backups-checked"
  exit 0
fi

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
# stderr apart: a kubectl warning (k3s's own kubectl, before the pinned one is installed) is not an
# object that isn't Ready.
if ! nr="$(not_ready 2>"$work/not-ready.err")"; then log "cannot read Flux objects: $(tail -3 "$work/not-ready.err" | tr "\n" " ")"; exit 1; fi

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
# The lab namespaces to inspect for not-Ready list $1, each once: those of up to 3 Kustomizations,
# real failures before ones only waiting on a dependency (a failure leaves its dependents waiting,
# and they would hide it), then failed HelmReleases' own and target namespaces (no cap: the
# lab namespaces are few).
report_namespaces() {
  local ks hr ns
  {
    awk -F: '/^Kustomization\/flux-system\// {n = $1; sub(/.*\//, "", n)
      if (/dependency .* is not ready/) w[++nw] = n; else if (c++ < 3) print n}
      END {for (i = 1; i <= nw && c < 3; i++) {print w[i]; c++}}' <<<"$1" |
      while read -r ks; do namespaces_of "$ks"; done
    awk -F: '/^HelmRelease\// {split($1, p, "/"); print p[2], p[3]}' <<<"$1" |
      while read -r ns hr; do
        echo "$ns"; k -n "$ns" get helmrelease "$hr" -o jsonpath='{.spec.targetNamespace}' 2>/dev/null || true; echo
      done
  } | tr ' ' '\n' | awk -v lab="$INSPECT_NS" 'BEGIN {split(lab, l, " "); for (i in l) ok[l[i]] = 1} ok[$1] && !seen[$1]++'
}
# fail <description> <body-file>: status failure, then open the issue or comment on it. Returns 1
# if any GitHub call failed (explicitly: callers may run it where set -e is off).
fail() {
  local title="fix: VM smoke failed on ${sha:0:7}" n
  status "$sha" failure "$1" || return 1
  publishable "$2"
  n="$(open_issue "$title")" || return 1
  [[ -n "$n" ]] || { create_issue "$title" "$2"; return; }
  python3 -c 'import json, sys; print(json.dumps({"body": open(sys.argv[1]).read()}))' "$2" >"$work/issue.json"
  gh POST "/repos/$GITHUB_REPO/issues/$n/comments" "$work/issue.json" >/dev/null || return 1
  log "commented on issue #$n"
}
done_with() { verified="$sha" pending="" since=0; save_state; }

# Report first, then save the commit as verified: a report that fails is retried next minute, and a
# repeated red comments on the open issue (found by title) instead of opening another.
if [[ -n "$nr" ]]; then
  ((waited < READY_TIMEOUT)) && exit 0
  {
    echo "The VM verify agent (deploy/verify.sh) found Flux not Ready at \`$rev\` after ${waited}s."
    echo; echo "### Flux objects not Ready"; echo '```'; echo "$nr"; echo '```'
    for ns in $(report_namespaces "$nr"); do echo; echo "### Inspect: $ns"; echo '```'; inspect "$ns"; echo '```'; done
  } >"$work/body.md"
  first="$(awk '!/dependency .* is not ready/ {print; exit}' <<<"$nr")" # the failure, not a wait
  fail "Flux not Ready at ${sha:0:7} after ${waited}s: $(cut -d: -f1 <<<"${first:-$nr}" | awk 'NR == 1')" "$work/body.md" || exit 1
  done_with
  exit 0
fi

# ---------------------------------------------------------------- pinned tools
host="${VERIFY_ARTIFACT_HOST:-$(k -n flux-system get service source-controller -o jsonpath='{.spec.clusterIP}')}"
path="/${url#*://*/}"
# fetch_failed <why>: retry next minute; red once the commit has waited READY_TIMEOUT.
fetch_failed() {
  log "$1; retrying next minute"
  ((waited < READY_TIMEOUT)) && exit 1
  printf 'The VM verify agent (deploy/verify.sh) could not get the tree of %s after %ss: %s\n' "\`$rev\`" "$waited" "$1" >"$work/body.md"
  fail "not verified: $1" "$work/body.md" || exit 1
  done_with; exit 0
}
curl -fsS --noproxy '*' -m 120 -o "$work/artifact.tgz" "http://$host$path" || fetch_failed "cannot fetch the artifact from source-controller"
got="sha256:$(sha256sum "$work/artifact.tgz" | cut -d' ' -f1)"
[[ "$got" == "$digest" ]] || fetch_failed "artifact digest $got is not the GitRepository's $digest"
mkdir "$work/tree" && tar -xzf "$work/artifact.tgz" --no-same-owner -C "$work/tree"
find "$work/tree" -name '*.sh' -exec chmod +x {} + # the artifact may not keep file modes
cd "$work/tree"
INSTALL_ONLY="kubectl gitleaks" BIN_DIR="$VERIFY_HOME/bin" scripts/install-tools.sh >/dev/null ||
  fetch_failed "installing the pinned kubectl/gitleaks failed"
status "$sha" success "Flux applied ${sha:0:7}: every Kustomization and HelmRelease is Ready" || exit 1

# ---------------------------------------------------------------- last verified tree
# Only green commits get here, so `current` is always the last verified commit. A problem keeping
# the tree only warns: it must not turn vm-smoke red.
keep_tree() {
  local rel="$TREES/releases/$sha"
  mkdir -p "$TREES/releases" && rm -rf "$rel.partial" && cp -R "$work/tree" "$rel.partial" &&
    rm -rf "$rel" && mv "$rel.partial" "$rel" && touch "$rel" &&
    ln -sfn "releases/$sha" "$TREES/current.tmp" && mv -T "$TREES/current.tmp" "$TREES/current" || return 1
  # Keep the 5 newest trees, never the current one.
  find "$TREES/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -rn |
    tail -n +6 | cut -d' ' -f2- | { grep -vxF "$rel" || true; } | xargs -r rm -rf
}
cd /
keep_tree 2>&1 || log "WARNING: could not keep the tree of ${sha:0:7} in $TREES (bootstrap-vm.sh creates it for labverify)"
done_with
