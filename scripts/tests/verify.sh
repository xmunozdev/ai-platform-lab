#!/usr/bin/env bash
# #142 AC8: deploy/verify.sh against a fake kubectl, a stub GitHub API (which also serves the Flux
# artifact) and a fake tree. The agent runs no smoke (ADR 0022): it reports Flux health only.
# Run by scripts/tests/run.sh; prints ok/FAIL lines, exits 1 on any failure.
# pass/fail always return 0, so `cond && pass || fail` is a safe if/else here.
# shellcheck disable=SC2015
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
fails=0
pass() { echo "ok   verify: $1"; }
fail() { echo "FAIL verify: $1${2:+: $2}"; fails=$((fails + 1)); }

tmp="$(mktemp -d)"
server=""
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() { [[ -n "$server" ]] && kill "$server" 2>/dev/null; rm -rf "$tmp"; }
trap cleanup EXIT
export FAKE="$tmp/fake"
mkdir -p "$FAKE" "$tmp/bin" "$tmp/home/.kube" "$tmp/tree/scripts"

# --- the fake tree Flux would have fetched
printf '#!/bin/sh\nexit 0\n' >"$tmp/tree/scripts/install-tools.sh"
# No exec bits, as in a Flux artifact that drops file modes: verify.sh sets them.
chmod -x "$tmp/tree/scripts/install-tools.sh"
tar -czf "$FAKE/lab.tar.gz" -C "$tmp/tree" .
echo "sha256:$(sha256sum "$FAKE/lab.tar.gz" | cut -d' ' -f1)" >"$FAKE/digest"

# --- fake kubectl: Flux objects from $FAKE, inspect output is canned; every call is logged
cat >"$tmp/bin/kubectl" <<'EOF'
#!/usr/bin/env bash
echo "$*" >>"$FAKE/kubectl.log"
# k3s's own kubectl warns on stderr when /etc/rancher/k3s/config.yaml isn't readable (#191).
[[ -f "$FAKE/warn" ]] && echo 'WARN[0000] open /etc/rancher/k3s/config.yaml: permission denied' >&2
case "$*" in
  *"--kubeconfig"*"describe pod"*) [[ -f "$FAKE/big" ]] && { echo Containers:; seq 1 100000; } || echo "fake-inspect: $*" ;;
  *"get gitrepository lab"*) echo "main@sha1:$(cat "$FAKE/sha") $(cat "$FAKE/digest") http://source-controller.flux-system.svc.cluster.local./artifact/lab.tar.gz" ;;
  *"get kustomizations.kustomize.toolkit.fluxcd.io,helmreleases"*) cat "$FAKE/flux.json" ;;
  *"get kustomization "*) echo '{"status":{"inventory":{"entries":[{"id":"platform_b_apps_Deployment","v":"v1"},{"id":"kube-system_x_apps_Deployment","v":"v1"}]}}}' ;;
  *"--kubeconfig"*"get pods --no-headers"*) echo "b-1 0/1 CrashLoopBackOff 3 1m" ;;
  *"--kubeconfig"*) echo "fake-inspect: $*" ;;
  *) echo "fake kubectl: unexpected $*" >&2; exit 1 ;;
esac
EOF
chmod +x "$tmp/bin/kubectl"
# gitleaks: the pinned one when installed (CI, cloud sessions), else a stand-in for its github-pat rule.
if ! command -v gitleaks >/dev/null; then
  printf '#!/bin/sh\n! grep -qE "ghp_[0-9A-Za-z]{36}"\n' >"$tmp/bin/gitleaks"; chmod +x "$tmp/bin/gitleaks"
fi
# flux.json <ready True|False> [message]: one Kustomization at main@sha1:$(cat $FAKE/sha).
flux_json() {
  python3 -c 'import json, sys
print(json.dumps({"items": [{"kind": "Kustomization", "metadata": {"name": "b", "namespace": "flux-system", "generation": 1},
  "spec": {"sourceRef": {"kind": "GitRepository", "name": "lab"}},
  "status": {"observedGeneration": 1, "lastAppliedRevision": "main@sha1:" + sys.argv[3],
             "conditions": [{"type": "Ready", "status": sys.argv[1], "message": sys.argv[2]}]}}]}))' \
    "$1" "${2:-Applied}" "$(cat "$FAKE/sha")" >"$FAKE/flux.json"
}

# --- stub GitHub API (+ the artifact): logs "METHOD path body" per request to $FAKE/api.log
cat >"$tmp/stub.py" <<'EOF'
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
F = os.environ["FAKE"]
issues = []
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def note(self, body=""):
        with open(F + "/api.log", "a") as f:
            f.write(f"{self.command} {self.path} {body}\n")
    def do_GET(self):
        if self.path == "/artifact/lab.tar.gz":
            with open(F + "/artifact.log", "a") as f: f.write("fetched\n")
            return self.reply(200, open(F + "/lab.tar.gz", "rb").read(), "application/gzip")
        self.note()
        if self.headers.get("Authorization") != "Bearer fake-token": return self.reply(401, {})
        if self.path.startswith("/repos/o/r/issues?"):
            return self.reply(200, [i for i in issues if i["state"] == "open"])
        self.reply(404, {})
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.note(body)
        if self.headers.get("Authorization") != "Bearer fake-token": return self.reply(401, {})
        if self.path.startswith("/repos/o/r/statuses/") and os.path.exists(F + "/fail-state") \
                and json.loads(body)["state"] == open(F + "/fail-state").read().strip():
            return self.reply(502, {})
        if self.path == "/repos/o/r/issues":
            d = json.loads(body); d.update(number=100 + len(issues), state="open"); issues.append(d)
            return self.reply(201, d)
        self.reply(201, {})
s = HTTPServer(("127.0.0.1", 0), H)
open(F + "/port", "w").write(str(s.server_port))
s.serve_forever()
EOF
python3 "$tmp/stub.py" & server=$!
for _ in $(seq 1 50); do [[ -s "$FAKE/port" ]] && break; sleep 0.1; done
port="$(cat "$FAKE/port")"
echo fake-token >"$tmp/token"

run() { # runs deploy/verify.sh; output in $FAKE/out
  : >"$FAKE/api.log"; : >"$FAKE/kubectl.log"; : >"$FAKE/artifact.log"
  PATH="$tmp/bin:$PATH" NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 VERIFY_HOME="$tmp/home" \
    VERIFY_TOKEN_FILE="$tmp/token" GITHUB_API="http://127.0.0.1:$port" GITHUB_REPO=o/r \
    VERIFY_ARTIFACT_HOST="127.0.0.1:$port" VERIFY_TREES="$tmp/srv" "${@}" deploy/verify.sh >"$FAKE/out" 2>&1
}
calls() { grep -oE '^(GET|POST) [^ ]*' "$FAKE/api.log" | sed -E 's/\?.*//; s/[0-9a-f]{40}/SHA/' | tr '\n' ';'; }
states() { grep -oE '"state": "[a-z]+"' "$FAKE/api.log" | cut -d'"' -f4 | tr '\n' ' '; }
sha1=1111111111111111111111111111111111111111
sha2=2222222222222222222222222222222222222222
sha3=3333333333333333333333333333333333333333
sha4=4444444444444444444444444444444444444444

# 1. Flux Ready at a new commit -> pending, fetch + tools, success.
echo $sha1 >"$FAKE/sha"; flux_json True
run env; rc=$?
[[ $rc == 0 && "$(states)" == "pending success " && "$(calls)" == "POST /repos/o/r/statuses/SHA;POST /repos/o/r/statuses/SHA;" && -s "$FAKE/artifact.log" ]] &&
  grep -q '"context": "vm-smoke"' "$FAKE/api.log" && grep -q '"description": "Flux applied 1111111: every Kustomization and HelmRelease is Ready"' "$FAKE/api.log" &&
  [[ "$(readlink "$tmp/srv/current")" == "releases/$sha1" && -x "$tmp/srv/current/scripts/install-tools.sh" ]] &&
  pass "Ready -> pending, success (Flux applied), current -> its tree" || fail "Ready -> success" "rc=$rc $(calls) $(states) $(tail -3 "$FAKE/out")"

# 2. Same commit again -> nothing, not even the Flux objects or the token.
run env VERIFY_TOKEN_FILE=/nonexistent; rc=$?
[[ $rc == 0 && ! -s "$FAKE/api.log" && "$(wc -l <"$FAKE/kubectl.log")" == 1 ]] &&
  pass "no new revision -> no API call" || fail "no new revision -> no API call" "rc=$rc $(calls) $(cat "$FAKE/kubectl.log")"

# 3. The success POST fails -> the commit is not saved as verified; the next run posts it again.
echo $sha2 >"$FAKE/sha"; flux_json True; echo success >"$FAKE/fail-state"
run env; rc1=$?; st1="$(states)"; saved="$(cat "$tmp/home/state")"
rm "$FAKE/fail-state"
run env; rc=$?
[[ $rc1 != 0 && "$st1" == "pending success " && "$saved" != *"verified=$sha2"* && $rc == 0 && "$(states)" == "success " ]] &&
  grep -qx "verified=$sha2" "$tmp/home/state" &&
  pass "a failed status POST leaves the commit unverified; the next run retries" ||
  fail "a failed status POST is retried" "rc1=$rc1 st1=$st1 saved=$saved rc=$rc $(states) $(tail -2 "$FAKE/out")"

# 4. Flux not Ready: pending only, no fetch; after the timeout, failure + issue with Flux's message.
echo $sha3 >"$FAKE/sha"; flux_json False "kustomize build failed: boom"
run env; rc=$?
[[ $rc == 0 && "$(states)" == "pending " && ! -s "$FAKE/artifact.log" ]] &&
  pass "Flux not Ready yet -> pending" || fail "Flux not Ready yet -> pending" "rc=$rc $(states) $(tail -2 "$FAKE/out")"
run env VERIFY_READY_TIMEOUT=0; rc=$?
body="$(grep '^POST /repos/o/r/issues ' "$FAKE/api.log" | cut -d' ' -f3-)"
[[ $rc == 0 && "$(states)" == "failure " && ! -s "$FAKE/artifact.log" && "$body" == *"kustomize build failed: boom"* && "$body" == *"fix: VM smoke failed on 3333333"* ]] &&
  [[ "$body" == *"### Inspect: platform"* && "$body" == *"== describe b-1"* && "$body" != *"Inspect: kube-system"* ]] &&
  grep -q '"description": "Flux not Ready at 3333333' "$FAKE/api.log" &&
  pass "Flux not Ready after the timeout -> failure + issue with Flux's message and inspect output" ||
  fail "Flux not Ready after the timeout -> failure + issue" "rc=$rc $(calls) $(states) $(tail -2 "$FAKE/out")"

# 5. A report with something secret-shaped is withheld (gitleaks), the status still says why.
echo $sha4 >"$FAKE/sha"; flux_json False "token ghp_$(printf 'aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5')"
run env VERIFY_READY_TIMEOUT=0; rc=$?
body="$(grep '^POST /repos/o/r/issues ' "$FAKE/api.log" | cut -d' ' -f3-)"
[[ $rc == 0 && "$body" == *withheld* && "$body" != *ghp_* ]] && grep -q '"state": "failure"' "$FAKE/api.log" &&
  pass "a report gitleaks flags is withheld" || fail "a report gitleaks flags is withheld" "rc=$rc $(calls) ${body:0:300}"

# 6. A run while another holds the lock leaves at once.
echo $sha1 >"$FAKE/sha"
flock "$tmp/home/lock" sleep 3 & holder=$!
sleep 0.5
run env; rc=$?
wait "$holder"
[[ $rc == 0 && ! -s "$FAKE/api.log" && ! -s "$FAKE/kubectl.log" ]] && pass "at most one run at a time (lock)" || fail "lock" "rc=$rc $(calls)"

# 8. kubectl warnings on stderr don't count as not-Ready objects (#191).
echo $sha2 >"$FAKE/sha"; flux_json True; touch "$FAKE/warn"; rm -f "$tmp/home/state"
run env; rc=$?
[[ $rc == 0 && "$(states)" == "pending success " ]] &&
  pass "a kubectl warning on stderr doesn't block success" || fail "kubectl stderr warning blocks success" "rc=$rc $(states) $(tail -2 "$FAKE/out")"

# 9. Under systemd (SIGPIPE ignored), a long describe cut to 80 lines still reports (#191).
echo $sha3 >"$FAKE/sha"; flux_json False "health check failed"; touch "$FAKE/big"
run bash -c 'trap "" PIPE; exec "$@"' _ env VERIFY_READY_TIMEOUT=0; rc=$?
body="$(grep '^POST /repos/o/r/issues' "$FAKE/api.log" | cut -d' ' -f3-)"
[[ $rc == 0 && "$(states)" == "pending failure " && "$body" == *"== describe b-1"* && "$body" != *'\n81\n'* ]] &&
  pass "SIGPIPE ignored: the report is cut to 80 lines and posted" || fail "SIGPIPE ignored: report posted" "rc=$rc $(states) $(tail -2 "$FAKE/out")"
rm -f "$FAKE/warn" "$FAKE/big"

# 7. The token never reaches a command line or the output.
grep -q fake-token "$FAKE/out" && fail "token not in the output" || pass "token not in the output"
# shellcheck disable=SC2016 # literal text of deploy/verify.sh
grep -q -- '-K - "$GITHUB_API$2" <<<"header = ' deploy/verify.sh &&
  pass "token goes to curl on stdin (-K -), never in argv" || fail "token goes to curl on stdin"

exit $((fails > 0))
