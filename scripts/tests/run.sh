#!/usr/bin/env bash
# pass/fail always return 0, so `cond && pass || fail` is a safe if/else here.
# shellcheck disable=SC2015
# Self-tests for the lab's check tooling: policy rules and component dependency resolution.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
fails=0
pass() { echo "ok   $1"; }
fail() { echo "FAIL $1${2:+: $2}"; fails=$((fails + 1)); }

# --- policy.py: each case declares the rule it must trigger ("none" = must pass) ---
for f in scripts/tests/policy/*.yaml; do
  want="$(sed -n 's/^# expect: //p' "$f")"
  out="$(python3 scripts/policy.py --env vm <"$f")"; rc=$?
  if [[ "$want" == none ]]; then
    ((rc == 0)) && ! grep -q '^error' <<<"$out" && pass "policy $f passes" || fail "policy $f passes" "$out"
  else
    ((rc == 1)) && grep -q "^error: \[$want\]" <<<"$out" && pass "policy $f -> $want" || fail "policy $f -> $want" "$out"
  fi
done
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
echo "resources Deployment/nolimits  # init container sized by the chart" >"$tmp/ex"
python3 scripts/policy.py --exemptions "$tmp/ex" <scripts/tests/policy/no-limits.yaml >/dev/null &&
  pass "policy exemption with reason" || fail "policy exemption with reason"
echo "resources Deployment/nolimits" >"$tmp/ex-noreason"
python3 scripts/policy.py --exemptions "$tmp/ex-noreason" <scripts/tests/policy/no-limits.yaml >/dev/null 2>&1 &&
  fail "policy exemption without reason is rejected" || pass "policy exemption without reason is rejected"
python3 scripts/policy.py --env e2e <scripts/tests/policy/secret-values.yaml >/dev/null &&
  pass "policy allows fake Secrets in e2e" || fail "policy allows fake Secrets in e2e"

# --- components.sh on a throwaway repo: a <- b <- c, d independent ---
repo="$tmp/repo"; mkdir -p "$repo/scripts/lib" "$repo/infra/a" "$repo/platform/b" "$repo/platform/c" "$repo/platform/d"
cp scripts/lib/components.sh "$repo/scripts/lib/"
for c in infra/a platform/b platform/c platform/d; do touch "$repo/$c/install.sh"; done
echo "infra/a" >"$repo/platform/b/deps"; printf '# comment\nplatform/b\n' >"$repo/platform/c/deps"
git -C "$repo" init -q && git -C "$repo" add -A && git -C "$repo" -c user.email=t@t -c user.name=t commit -qm init
# shellcheck source=scripts/lib/components.sh
source "$repo/scripts/lib/components.sh"
[[ "$(resolve_order platform/c | tr '\n' ' ')" == "infra/a platform/b platform/c " ]] &&
  pass "resolve_order puts deps first" || fail "resolve_order puts deps first" "$(resolve_order platform/c)"
[[ "$(resolve_order platform/c platform/b | tr '\n' ' ')" == "infra/a platform/b platform/c " ]] &&
  pass "resolve_order dedupes" || fail "resolve_order dedupes"
echo "platform/x" >"$repo/platform/d/deps"
resolve_order platform/d >/dev/null 2>&1 && fail "unknown dep fails" || pass "unknown dep fails"
echo "platform/c" >"$repo/infra/a/deps"
resolve_order platform/c >/dev/null 2>&1 && fail "cycle fails" || pass "cycle fails"
rm "$repo/infra/a/deps" "$repo/platform/d/deps"
git -C "$repo" add -A && git -C "$repo" -c user.email=t@t -c user.name=t commit -qm fix >/dev/null || true
base="$(git -C "$repo" rev-parse HEAD)"
echo "x: 1" >"$repo/platform/b/values.yaml"
[[ "$(changed_components "$base" | tr '\n' ' ')" == "platform/b platform/c " ]] &&
  pass "changed_components adds dependents" || fail "changed_components adds dependents" "$(changed_components "$base")"
echo "# docs" >"$repo/platform/d/README.md"
[[ "$(changed_direct "$base" | tr '\n' ' ')" == "platform/b " ]] &&
  pass "changed_direct ignores Markdown-only changes" || fail "changed_direct ignores Markdown-only changes" "$(changed_direct "$base")"
rm "$repo/platform/d/README.md"
# A component in a slice's folder (ADR 0049) works like a flat one.
nest="$tmp/nest"; mkdir -p "$nest/scripts/lib" "$nest/infra/k3s" "$nest/platform/flat" "$nest/platform/edge/web/manifests" "$nest/tenants/acme/tools/calc"
cp scripts/lib/components.sh scripts/lib/flux.sh "$nest/scripts/lib/"; cp scripts/render.sh "$nest/scripts/"
for c in infra/k3s platform/flat platform/edge/web tenants/acme/tools/calc; do touch "$nest/$c/install.sh"; done
echo platform/flat >"$nest/platform/edge/web/deps"; echo platform/edge/web >"$nest/tenants/acme/tools/calc/deps"
echo 'resources: [d.yaml]' >"$nest/platform/edge/web/manifests/kustomization.yaml"
grep -v '^#' scripts/tests/policy/no-limits.yaml >"$nest/platform/edge/web/manifests/d.yaml"
git -C "$nest" init -q && git -C "$nest" add -A && git -C "$nest" -c user.email=t@t -c user.name=t commit -qm init
nested() { (cd "$nest" && bash -c 'source scripts/lib/components.sh; source scripts/lib/flux.sh; eval "$1"' _ "$1"); }
[[ "$(nested list_components | tr '\n' ' ')" == "infra/k3s platform/edge/web platform/flat tenants/acme/tools/calc " ]] &&
  pass "list_components finds flat, sliced and tenant components" || fail "list_components finds flat, sliced and tenant components" "$(nested list_components)"
[[ "$(nested 'resolve_order tenants/acme/tools/calc' | tr '\n' ' ')" == "platform/flat platform/edge/web tenants/acme/tools/calc " ]] &&
  pass "resolve_order crosses slices" || fail "resolve_order crosses slices"
# shellcheck disable=SC2016 # expanded by nested's bash
[[ "$(nested 'list_components | while read -r c; do flux_name "$c"; done' | tr '\n' ' ')" == "infra-k3s web flat calc " ]] &&
  pass "flux_name is the folder name in any slice" || fail "flux_name is the folder name in any slice"
echo "# x" >>"$nest/platform/edge/web/manifests/d.yaml"
git -C "$nest" -c user.email=t@t -c user.name=t commit -qam change
[[ "$(nested 'changed_components HEAD~1' | tr '\n' ' ')" == "platform/edge/web tenants/acme/tools/calc " ]] &&
  pass "changed_components finds a sliced component and its dependents" ||
  fail "changed_components finds a sliced component and its dependents" "$(nested 'changed_components HEAD~1')"
nestout="$("$nest/scripts/render.sh" platform/edge/web vm | python3 scripts/policy.py --env vm)"
grep -q '^error: \[resources\]' <<<"$nestout" && pass "a sliced component is rendered and policy-checked" || fail "a sliced component is rendered and policy-checked" "$nestout"
[[ -z "$(nested duplicate_names)" ]] && pass "duplicate_names: unique folder names pass" || fail "duplicate_names: unique folder names pass"
mkdir -p "$nest/tenants/acme/agents/web"; touch "$nest/tenants/acme/agents/web/install.sh"
[[ "$(nested duplicate_names)" == "web: platform/edge/web tenants/acme/agents/web" ]] &&
  pass "duplicate_names: two components with one folder name are named" || fail "duplicate_names: two components with one folder name are named" "$(nested duplicate_names)"
seq 40 >"$nest/platform/flat/README.md"
[[ -z "$(nested long_readmes)" ]] && pass "long_readmes: a 40-line README passes" || fail "long_readmes: a 40-line README passes" "$(nested long_readmes)"
seq 41 >"$nest/platform/edge/web/README.md"
[[ "$(nested long_readmes)" == "platform/edge/web/README.md: 41 lines" ]] &&
  pass "long_readmes: a 41-line README is named" || fail "long_readmes: a 41-line README is named" "$(nested long_readmes)"
[[ "$(smoke_plan targets platform/c | tr '\n' ' ')" == "skip infra/a skip platform/b smoke platform/c " ]] &&
  pass "smoke_plan smokes targets, skips deps" || fail "smoke_plan smokes targets, skips deps" "$(smoke_plan targets platform/c)"
[[ "$(smoke_plan all platform/c | tr '\n' ' ')" == "smoke infra/a smoke platform/b smoke platform/c " ]] &&
  pass "smoke_plan all smokes everything" || fail "smoke_plan all smokes everything"

# flux_managed: only components listed as ../../../<c>/flux in clusters/vm/components
mkdir -p "$repo/clusters/vm/components"
printf 'resources:\n  - ../../../platform/b/flux\n  # - ../../../platform/c/flux\n' >"$repo/clusters/vm/components/kustomization.yaml"
flux_managed platform/b && ! flux_managed platform/c && ! flux_managed platform/d && ! flux_managed platform &&
  pass "flux_managed: listed component yes; commented, unlisted or prefix no" || fail "flux_managed: listed yes, others no"
# flux_order: platform/delivery/flux right after its deps when a Flux-managed component is in the set
mkdir -p "$repo/platform/delivery/flux"; touch "$repo/platform/delivery/flux/install.sh"; echo infra/a >"$repo/platform/delivery/flux/deps"
[[ "$(flux_order platform/c | tr '\n' ' ')" == "infra/a platform/delivery/flux platform/b platform/c " &&
  "$(flux_order platform/d | tr '\n' ' ')" == "platform/d " ]] &&
  pass "flux_order: platform/delivery/flux first when needed, absent otherwise" ||
  fail "flux_order: platform/delivery/flux first when needed, absent otherwise" "$(flux_order platform/c | tr '\n' ' ')"
rm -r "$repo/platform/delivery/flux"
rm -r "$repo/clusters"
flux_managed platform/b && fail "flux_managed: no clusters/vm -> no" || pass "flux_managed: no clusters/vm -> no"

# install_all: x first; y and z (both need x) at the same time; w (needs y) after y; a failure stops it.
par="$tmp/par"; mkdir -p "$par/scripts/lib" "$par/logs"; cp scripts/lib/components.sh "$par/scripts/lib/"
# shellcheck disable=SC2016 # the stub expands $(date) itself
for c in x y z w; do
  mkdir -p "$par/platform/$c"
  printf '#!/bin/sh\necho "start %s $(date +%%s%%N)" >>"%s/trace"; sleep 0.4\n[ -e "%s/fail-%s" ] && exit 3\n[ -e "%s/slow-%s" ] && sleep 4.7\necho "end %s $(date +%%s%%N)" >>"%s/trace"\n' \
    "$c" "$par" "$par" "$c" "$par" "$c" "$c" "$par" >"$par/platform/$c/install.sh"
  chmod +x "$par/platform/$c/install.sh"
done
echo platform/x >"$par/platform/y/deps"; echo platform/x >"$par/platform/z/deps"; echo platform/y >"$par/platform/w/deps"
at() { awk -v k="$1 $2" '$1" "$2 == k {print $3}' "$par/trace"; }
# shellcheck disable=SC2016 # expanded by the inner bash
inst() { (cd "$par" && bash -c 'source scripts/lib/components.sh && install_all logs "$@"' _ platform/x platform/y platform/z platform/w); }
inst >/dev/null &&
  (($(at end x) < $(at start y) && $(at start z) < $(at end y) && $(at start y) < $(at end z) && $(at end y) < $(at start w))) &&
  pass "install_all: independent components at once, each after its deps" ||
  fail "install_all: independent components at once, each after its deps" "$(cat "$par/trace")"
rm -f "$par/trace"; touch "$par/fail-y"
if parout="$(inst 2>&1)"; then
  fail "install_all: a failed install fails the run" "$parout"
elif grep -q 'install platform/y failed (exit 3)' <<<"$parout" && [[ -z "$(at start w)" ]]; then
  pass "install_all: a failed install fails the run and its dependents never start"
else fail "install_all: a failed install fails the run and its dependents never start" "$parout"; fi
rm -f "$par/trace"; touch "$par/slow-z"
# shellcheck disable=SC2016 # expanded by the inner bash
if ! parout="$(cd "$par" && bash -c 'set -e; source scripts/lib/components.sh; install_all logs "$@"' _ platform/x platform/y platform/z 2>&1)" &&
  grep -q 'install platform/z stopped' <<<"$parout" && ! pgrep -f 'sleep 4.7' >/dev/null; then
  pass "install_all: under set -e a failure stops the installs still running, children included"
else fail "install_all: under set -e a failure stops the installs still running, children included" "$parout"; fi

# --- e2e.sh selection without a cluster: E2E_DRY_RUN prints installs and smoke decisions ---
mkdir -p "$repo/stubbin"; cp scripts/e2e.sh "$repo/scripts/"
# shellcheck disable=SC2016 # the stub expands $0 and $* itself
printf '#!/bin/sh\necho "$0 $*" >>"%s/stub-calls"\n' "$repo" >"$repo/stubbin/k3d"; chmod +x "$repo/stubbin/k3d"
cp "$repo/stubbin/k3d" "$repo/stubbin/kubectl"
e2e() { (cd "$repo" && PATH="$repo/stubbin:$PATH" E2E_DRY_RUN="${DRY-1}" "$repo/scripts/e2e.sh" "$@" 2>&1 | sed 's/^\[e2e *[0-9]*s\] //'); }
plan_of() { grep -E '^(install|smoke|skip smoke) ' <<<"$1" | tr '\n' ';'; } # installs, then smoke decisions
want_c="install infra/a;install platform/b;install platform/c;install infra/a again;install platform/b again;install platform/c again;"
want_c+="skip smoke infra/a (dependency);skip smoke platform/b (dependency);smoke platform/c;"
e2eout="$(e2e platform/c)"; [[ "$(plan_of "$e2eout")" == "$want_c" ]] &&
  pass "e2e <component>: installs deps twice, smokes only the target" || fail "e2e <component>: installs deps twice, smokes only the target" "$e2eout"
e2eout="$(e2e platform/c/)"; [[ "$(plan_of "$e2eout")" == "$want_c" ]] &&
  pass "e2e <component/>: trailing slash is the same target" || fail "e2e <component/>: trailing slash is the same target" "$e2eout"
e2eout="$(e2e platform/b platform/c)"; [[ "$(plan_of "$e2eout" | sed 's/install[^;]*;//g')" == "skip smoke infra/a (dependency);smoke platform/b;smoke platform/c;" ]] &&
  pass "e2e two targets: both smoked, dep skipped" || fail "e2e two targets: both smoked, dep skipped" "$e2eout"
e2eout="$(e2e --changed "$base")"; [[ "$(plan_of "$e2eout" | sed 's/install[^;]*;//g')" == "skip smoke infra/a (dependency);smoke platform/b;skip smoke platform/c (dependent: deployed, not smoked on PRs; nightly --all smokes it);" ]] &&
  pass "e2e --changed: changed smoked, dependent installed not smoked, dep skipped, unrelated absent" || fail "e2e --changed: changed smoked, dependent installed not smoked, dep skipped, unrelated absent" "$e2eout"
! grep -q '^install .* again$' <<<"$e2eout" && pass "e2e --changed: nothing installed twice" || fail "e2e --changed: nothing installed twice" "$e2eout"
e2eout="$(e2e --all)"; [[ "$(plan_of "$e2eout" | sed 's/install[^;]*;//g')" == "smoke infra/a;smoke platform/b;smoke platform/c;smoke platform/d;" ]] &&
  pass "e2e --all: every component smoked" || fail "e2e --all: every component smoked" "$e2eout"
fullout="$(e2e --full)"; [[ "$(plan_of "$fullout" | sed 's/install[^;]*;//g')" == "$(plan_of "$e2eout" | sed 's/install[^;]*;//g')" ]] &&
  grep -q '^install platform/d again$' <<<"$fullout" && ! grep -q '^install .* again$' <<<"$e2eout" &&
  pass "e2e --full smokes what --all does and installs twice; --all installs once" ||
  fail "e2e --full smokes what --all does and installs twice; --all installs once" "$fullout"
shards="$(for i in 1/2 2/2; do E2E_SHARD=$i e2e --all | grep '^smoke '; done | sort)"
[[ "$shards" == "$(grep '^smoke ' <<<"$e2eout" | sort)" && "$(E2E_SHARD=1/2 e2e --all | grep -c '^smoke ')" == 2 ]] && ! E2E_SHARD=3/2 e2e --all >/dev/null &&
  pass "E2E_SHARD: the parts together smoke every component once" || fail "E2E_SHARD: the parts together smoke every component once" "$shards"
e2eout="$(E2E_NO_SMOKE=1 e2e --changed "$base")"; [[ "$(plan_of "$e2eout")" != *"smoke platform/b;"* && "$(plan_of "$e2eout")" == *"install platform/b;"* ]] &&
  pass "E2E_NO_SMOKE=1 --changed: installs, runs no smoke" || fail "E2E_NO_SMOKE=1 --changed: installs, runs no smoke" "$e2eout"
e2eout="$(E2E_NO_SMOKE=1 e2e --all)"; [[ "$(plan_of "$e2eout" | sed 's/install[^;]*;//g')" == "smoke infra/a;smoke platform/b;smoke platform/c;smoke platform/d;" ]] &&
  pass "E2E_NO_SMOKE=1 --all: the nightly still smokes every component" || fail "E2E_NO_SMOKE=1 --all: the nightly still smokes every component" "$e2eout"
[[ ! -e "$repo/stub-calls" ]] && pass "e2e dry run never touches k3d/kubectl" || fail "e2e dry run never touches k3d/kubectl" "$(cat "$repo/stub-calls")"
if e2eout="$(DRY='' E2E_FORCE_FAIL=1 e2e --all)"; then fail "E2E_FORCE_FAIL exits 1" "$e2eout"
elif grep -q '^FAIL forced' <<<"$e2eout" && [[ ! -e "$repo/stub-calls" ]]; then pass "E2E_FORCE_FAIL exits 1 with a FAIL line, before the cluster"
else fail "E2E_FORCE_FAIL exits 1 with a FAIL line, before the cluster" "$e2eout"; fi

# --reuse: the kept cluster only; stubs answer as if it exists while $repo/kept does.
rm -f "$repo/stub-calls"
# shellcheck disable=SC2016 # the stub expands $0 and $* itself
printf '#!/bin/sh\necho "$0 $*" >>"%s/stub-calls"\n[ -e "%s/kept" ]\n' "$repo" "$repo" >"$repo/stubbin/k3d"
cp "$repo/stubbin/k3d" "$repo/stubbin/kubectl"
touch "$repo/kept"
e2eout="$(GITHUB_ACTIONS='' e2e --reuse platform/c/)" # a local run, also when the self-tests run in CI
[[ "$(plan_of "$e2eout")" == "install platform/c;smoke platform/c;" ]] && ! grep -q 'cluster create\|registry create' "$repo/stub-calls" &&
  pass "e2e --reuse: no cluster, no deps; installs and smokes only the target" ||
  fail "e2e --reuse: no cluster, no deps; installs and smokes only the target" "$e2eout"
rm "$repo/kept"; s0=$SECONDS
if e2eout="$(GITHUB_ACTIONS='' DRY='' e2e --reuse platform/c)"; then fail "e2e --reuse without a kept cluster fails" "$e2eout"
elif [[ "$e2eout" == *"E2E_KEEP=1"* && -z "$(plan_of "$e2eout")" ]] && ((SECONDS - s0 < 5)); then
  pass "e2e --reuse without a kept cluster fails fast, naming E2E_KEEP=1"
else fail "e2e --reuse without a kept cluster fails fast, naming E2E_KEEP=1" "$e2eout"; fi
touch "$repo/kept"; rm -f "$repo/stub-calls"
e2eout="$(GITHUB_ACTIONS=true DRY='' e2e --reuse platform/c)"
[[ $? == 2 && "$e2eout" == *"local runs only"* && ! -e "$repo/stub-calls" ]] &&
  pass "e2e --reuse refused in CI (GITHUB_ACTIONS=true)" || fail "e2e --reuse refused in CI (GITHUB_ACTIONS=true)" "$e2eout"
rm -f "$repo/kept" "$repo/stub-calls"

# k3d create: a transient registry error is retried, any other error (a missing tag) is not. kubectl fails to stop the run there.
# shellcheck disable=SC2016 # the stub expands $0 and $* itself
printf '#!/bin/sh\necho "$0 $*" >>"%s/stub-calls"\ncase "$*" in "cluster create"*) [ -e "%s/pulled" ] && exit 0; [ -n "$PULL" ] && touch "%s/pulled"; echo "$ERR"; exit 1;; esac\n' \
  "$repo" "$repo" "$repo" >"$repo/stubbin/k3d"
printf '#!/bin/sh\nexit 1\n' >"$repo/stubbin/kubectl"
creates() { grep -c 'cluster create' "$repo/stub-calls"; }
e2eout="$(DRY='' E2E_PULL_BACKOFF=0 PULL=1 ERR="docker failed to pull the image: 503 Service Unavailable" e2e platform/c)"
[[ "$(creates)" == 2 && "$e2eout" == *"transient registry/network error (attempt 1/3), retrying"* ]] &&
  pass "e2e: k3d create retries a transient registry error" || fail "e2e: k3d create retries a transient registry error" "$e2eout"
rm -f "$repo/stub-calls" "$repo/pulled"
if e2eout="$(DRY='' E2E_PULL_BACKOFF=0 ERR="docker failed to pull the image: manifest unknown" e2e platform/c)"; then fail "e2e: k3d create fails at once on other errors" "$e2eout"
elif [[ "$(creates)" == 1 && "$e2eout" == *"manifest unknown"* ]]; then pass "e2e: k3d create fails at once on other errors, showing k3d's output"
else fail "e2e: k3d create fails at once on other errors, showing k3d's output" "$e2eout"; fi
rm -f "$repo/stub-calls" "$repo/pulled"
# shellcheck disable=SC2016 # the stub expands $0 and $* itself
printf '#!/bin/sh\necho "$0 $*" >>"%s/stub-calls"\n' "$repo" >"$repo/stubbin/k3d"; cp "$repo/stubbin/k3d" "$repo/stubbin/kubectl"

rm "$repo/platform/b/values.yaml"
[[ -z "$(changed_components "$base")" ]] && pass "no change, no components" || fail "no change, no components"

# pin_only: a digest pin of our own image on the same tag is all the diff, and nothing else is.
prepo="$tmp/pinrepo"; mkdir -p "$prepo/scripts/lib" "$prepo/platform/p"
cp scripts/lib/components.sh "$prepo/scripts/lib/"
printf 'spec:\n  image: ghcr.io/xmunozdev/p:1.2.0\n  replicas: 1\n' >"$prepo/platform/p/p.yaml"
git -C "$prepo" init -q && git -C "$prepo" add -A && git -C "$prepo" -c user.email=t@t -c user.name=t commit -qm init
pbase="$(git -C "$prepo" rev-parse HEAD)"
pin_case() { # <want 0|1> <what> <file text>: commit the text, ask pin_only, roll back
  printf '%b' "$3" >"$prepo/platform/p/p.yaml"
  git -C "$prepo" -c user.email=t@t -c user.name=t commit -qam case
  local rc=0; (source "$prepo/scripts/lib/components.sh"; pin_only "$pbase") || rc=1
  ((rc == $1)) && pass "pin_only: $2" || fail "pin_only: $2"
  git -C "$prepo" reset -q --hard "$pbase"
}
digest="@sha256:$(printf 'a%.0s' {1..64})"
pin_case 0 "a digest on the same tag is a pin" "spec:\n  image: ghcr.io/xmunozdev/p:1.2.0$digest\n  replicas: 1\n"
pin_case 1 "a new tag is not" "spec:\n  image: ghcr.io/xmunozdev/p:1.3.0$digest\n  replicas: 1\n"
pin_case 1 "a pin plus another change is not" "spec:\n  image: ghcr.io/xmunozdev/p:1.2.0$digest\n  replicas: 2\n"
pin_case 1 "another image is not" "spec:\n  image: docker.io/library/p:1.2.0$digest\n  replicas: 1\n"

# e2e: a Flux-managed component pulls in platform/delivery/flux right after infra/k3s, and
# infra/k3s is installed again once Flux is up (that hands it over to Flux).
mkdir -p "$repo/infra/k3s" "$repo/platform/delivery/flux" "$repo/clusters/vm/components"
touch "$repo/infra/k3s/install.sh" "$repo/platform/delivery/flux/install.sh"; echo infra/k3s >"$repo/platform/delivery/flux/deps"
printf 'resources:\n  - ../../../infra/k3s/flux\n  - ../../../platform/b/flux\n' >"$repo/clusters/vm/components/kustomization.yaml"
e2eout="$(e2e platform/b)"
[[ "$(plan_of "$e2eout")" == "install infra/k3s;install platform/delivery/flux;install infra/k3s;install infra/a;install platform/b;install infra/k3s again;install platform/delivery/flux again;install infra/a again;install platform/b again;skip smoke infra/a (dependency);smoke platform/b;" ]] &&
  pass "e2e Flux-managed component: platform/delivery/flux after infra/k3s, infra/k3s handed over" ||
  fail "e2e Flux-managed component: platform/delivery/flux after infra/k3s, infra/k3s handed over" "$e2eout"
rm -r "$repo/infra/k3s" "$repo/platform/delivery/flux" "$repo/clusters"

# --- scripts/lib/flux_check.py: dependsOn = deps, prune annotation ---
fc="$tmp/fc"; mkdir -p "$fc/clusters/vm/components" "$fc/infra/a" "$fc/platform/b/flux" "$fc/platform/b/manifests"
printf 'resources: [lab-root.yaml]\n' >"$fc/clusters/vm/kustomization.yaml"
printf 'apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata: {name: lab-root, namespace: flux-system}\nspec: {path: ./clusters/vm/components}\n' >"$fc/clusters/vm/lab-root.yaml"
printf 'resources:\n  - ../../../platform/b/flux\n' >"$fc/clusters/vm/components/kustomization.yaml"
echo infra/a >"$fc/platform/b/deps"
printf 'resources: [sync.yaml]\n' >"$fc/platform/b/flux/kustomization.yaml"
printf 'resources: [ns.yaml]\n' >"$fc/platform/b/manifests/kustomization.yaml"
sync() { printf 'apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata: {name: b, namespace: flux-system}\nspec: {path: ./platform/b/manifests%s}\n' "$1" >"$fc/platform/b/flux/sync.yaml"; }
ns() { printf 'apiVersion: v1\nkind: Namespace\nmetadata: {name: b%s}\n' "$1" >"$fc/platform/b/manifests/ns.yaml"; }
sync ', dependsOn: [{name: infra-a}], wait: true'; ns ', annotations: {kustomize.toolkit.fluxcd.io/prune: disabled}'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)" && pass "flux_check: dependsOn = deps, annotated Namespace" ||
  fail "flux_check: dependsOn = deps, annotated Namespace" "$fco"
cp -r "$fc" "$tmp/fcs"; mkdir "$tmp/fcs/platform/edge"; mv "$tmp/fcs/platform/b" "$tmp/fcs/platform/edge/b"
sed -i 's|platform/b/|platform/edge/b/|' "$tmp/fcs/clusters/vm/components/kustomization.yaml" "$tmp/fcs/platform/edge/b/flux/sync.yaml"
fco="$(python3 scripts/lib/flux_check.py "$tmp/fcs" 2>&1)" && pass "flux_check: a sliced component keeps its folder name as Flux name" ||
  fail "flux_check: a sliced component keeps its folder name as Flux name" "$fco"
sync ', wait: true'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"dependsOn [] must equal the deps of platform/b"* ]] && pass "flux_check: dependsOn missing a dep fails" ||
  fail "flux_check: dependsOn missing a dep fails" "$fco"
sync ', dependsOn: [{name: infra-a}], wait: true'; ns ''
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"Namespace/b (in platform/b/manifests): Namespaces, CRDs and PVCs need"* ]] &&
  pass "flux_check: Namespace without prune: disabled fails" || fail "flux_check: Namespace without prune: disabled fails" "$fco"
ns ', annotations: {kustomize.toolkit.fluxcd.io/prune: disabled}'
# Wait: false only with healthChecks.
sync ', dependsOn: [{name: infra-a}], wait: false'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"needs wait: true, or wait: false with healthChecks"* ]] &&
  pass "flux_check: wait: false without healthChecks fails" || fail "flux_check: wait: false without healthChecks fails" "$fco"
sync ', dependsOn: [{name: infra-a}], wait: false, healthChecks: [{kind: Deployment, name: x, namespace: b}]'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)" && pass "flux_check: wait: false with healthChecks passes" ||
  fail "flux_check: wait: false with healthChecks passes" "$fco"
# PostBuild substitutes only its ${var}s; $$ (mangled to $) fails, $${…} and disabled pass.
sync ', dependsOn: [{name: infra-a}], wait: true, postBuild: {substituteFrom: [{kind: ConfigMap, name: s}]}'
printf 'resources: [ns.yaml, cm.yaml]\n' >"$fc/platform/b/manifests/kustomization.yaml"
cm() { printf 'apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c%s}\ndata: {v: "%s"}\n' "$1" "$2" >"$fc/platform/b/manifests/cm.yaml"; }
# shellcheck disable=SC2016 # literal $ forms are the test data
cm '' 'site ${site} cel $${env:X} bare $foo'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)" && pass "flux_check: postBuild with \${var}, \$\${…} and bare \$foo passes" ||
  fail "flux_check: postBuild with \${var}, \$\${…} and bare \$foo passes" "$fco"
# shellcheck disable=SC2016 # literal $ forms are the test data
cm '' 'price $$5'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"ConfigMap/c (Kustomization b, postBuild): substitution changes more"* ]] &&
  pass "flux_check: postBuild mangling \$\$ fails" || fail "flux_check: postBuild mangling \$\$ fails" "$fco"
# shellcheck disable=SC2016 # literal $ forms are the test data
cm '' 'collector ${env:X}'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"flux envsubst --strict failed"* ]] &&
  pass "flux_check: postBuild with an unescaped \${env:X} fails" || fail "flux_check: postBuild with an unescaped \${env:X} fails" "$fco"
# shellcheck disable=SC2016 # literal $ forms are the test data
cm ', annotations: {kustomize.toolkit.fluxcd.io/substitute: disabled}' 'collector ${env:X} $$'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)" && pass "flux_check: substitute: disabled objects are skipped" ||
  fail "flux_check: substitute: disabled objects are skipped" "$fco"
# A PVC without prune: disabled fails. An object of a listed component's e2e/ on the VM fails.
printf 'apiVersion: v1\nkind: PersistentVolumeClaim\nmetadata: {name: data, namespace: b}\n' >"$fc/platform/b/manifests/pvc.yaml"
printf 'resources: [ns.yaml, pvc.yaml]\n' >"$fc/platform/b/manifests/kustomization.yaml"
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"PersistentVolumeClaim/data (in platform/b/manifests): Namespaces, CRDs and PVCs need"* ]] &&
  pass "flux_check: PVC without prune: disabled fails" || fail "flux_check: PVC without prune: disabled fails" "$fco"
printf 'apiVersion: v1\nkind: PersistentVolumeClaim\nmetadata: {name: data, namespace: b, annotations: {kustomize.toolkit.fluxcd.io/prune: disabled}}\n' >"$fc/platform/b/manifests/pvc.yaml"
mkdir -p "$fc/platform/b/e2e"; printf 'resources: [stand-in.yaml]\n' >"$fc/platform/b/e2e/kustomization.yaml"
printf 'apiVersion: v1\nkind: ConfigMap\nmetadata: {name: stand-in, namespace: b}\n' >"$fc/platform/b/e2e/stand-in.yaml"
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)" && pass "flux_check: annotated PVC, e2e/ objects kept off the VM pass" ||
  fail "flux_check: annotated PVC, e2e/ objects kept off the VM pass" "$fco"
printf 'resources: [ns.yaml, pvc.yaml, ../e2e]\n' >"$fc/platform/b/manifests/kustomization.yaml"
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"ConfigMap/stand-in (in platform/b/manifests): is an e2e object of platform/b/e2e"* ]] &&
  pass "flux_check: an e2e/ object on the VM fails" || fail "flux_check: an e2e/ object on the VM fails" "$fco"

# --- deploy/k3s-config.sh: write once, then no change; replace a different file, keep a backup ---
cfg="$tmp/k3s/config.yaml"
[[ "$(deploy/k3s-config.sh "$cfg")" == changed ]] && grep -qx '  - nodeport-addresses=127.0.0.1/32' "$cfg" &&
  pass "k3s-config writes nodeport-addresses" || fail "k3s-config writes nodeport-addresses" "$(cat "$cfg" 2>&1)"
before="$(stat -c %Y.%i "$cfg")"
[[ "$(deploy/k3s-config.sh "$cfg")" == unchanged && "$(stat -c %Y.%i "$cfg")" == "$before" ]] &&
  pass "k3s-config second run: unchanged, file untouched" || fail "k3s-config second run: unchanged, file untouched"
echo "write-kubeconfig-mode: 644" >"$cfg"
[[ "$(deploy/k3s-config.sh "$cfg")" == changed && "$(cat "$cfg".bak.*)" == "write-kubeconfig-mode: 644" ]] &&
  pass "k3s-config replaces a different file and keeps a backup" || fail "k3s-config replaces a different file and keeps a backup"
[[ "$(stat -c %a "$cfg")" == 600 ]] && pass "k3s-config file is 0600" || fail "k3s-config file is 0600" "$(stat -c %a "$cfg")"
grep -qF -- '--kube-proxy-arg=nodeport-addresses=127.0.0.1/32@server:0' scripts/e2e.sh &&
  pass "e2e passes the same kube-proxy arg to k3d" || fail "e2e passes the same kube-proxy arg to k3d"
# --- deploy/firewall.sh: retries ufw, never ends with the firewall off ---
fw() { # <fail_left> [no_enable | match:<text>]: run firewall.sh against the ufw stub; prints its output, returns its exit code
  local d="$tmp/ufw.$1${2:+-${2//[^a-z0-9]/_}}"; mkdir -p "$d"; echo "$1" >"$d/fail_left"
  case "${2:-}" in no_enable) touch "$d/no_enable" ;; match:*) echo "${2#match:}" >"$d/fail_match" ;; esac
  UFW_STUB_DIR="$d" UFW_RETRY_DELAY=0 PATH="$PWD/scripts/tests/fixtures/ufw-stub:$PATH" deploy/firewall.sh 22 10.42.0.0/16 10.43.0.0/16 2>&1
}
fwout="$(fw 0)" && grep -q 'active, default deny incoming' <<<"$fwout" &&
  pass "firewall: clean run ends active" || fail "firewall: clean run ends active" "$fwout"
fwout="$(fw 1)" && grep -q 'active, default deny incoming' <<<"$fwout" &&
  pass "firewall: one ufw failure is retried, ends active" || fail "firewall: one ufw failure is retried, ends active" "$fwout"
if fwout="$(fw 99)"; then fail "firewall: ufw keeps failing -> non-zero" "$fwout"
elif grep -q 'firewall NOT active' <<<"$fwout" && grep -qF 'ufw --force enable' <<<"$fwout"; then pass "firewall: ufw keeps failing -> non-zero, says NOT active"
else fail "firewall: ufw keeps failing -> non-zero, says NOT active" "$fwout"; fi
fwlast="$tmp/ufw.99"
grep -q -- '--force enable' "$fwlast/calls" && fail "firewall: no SSH rule -> ufw is never enabled (no lockout)" ||
  pass "firewall: no SSH rule -> ufw is never enabled (no lockout)"
if fwout="$(fw 0 no_enable)"; then fail "firewall: enable 'succeeds' but status inactive -> non-zero" "$fwout"
elif grep -q 'firewall NOT active' <<<"$fwout"; then pass "firewall: enable 'succeeds' but status inactive -> non-zero"
else fail "firewall: enable 'succeeds' but status inactive -> non-zero" "$fwout"; fi
if fwout="$(fw 0 match:10.43.0.0/16)"; then fail "firewall: active but a rule failed -> non-zero" "$fwout"
elif grep -q 'active, but these steps failed: allow services' <<<"$fwout"; then pass "firewall: active but a rule failed -> non-zero, names the step"
else fail "firewall: active but a rule failed -> non-zero, names the step" "$fwout"; fi
# shellcheck disable=SC2016 # literal $HERE in bootstrap-vm.sh
grep -q '"$HERE/firewall.sh"' deploy/bootstrap-vm.sh && ! grep -qE '^\s+ufw (default|allow|--force)' deploy/bootstrap-vm.sh &&
  pass "bootstrap configures ufw only through firewall.sh" || fail "bootstrap configures ufw only through firewall.sh"
# --- platform/ai-gateway/agentgateway/check-nodeports.sh: the NodePort is applied only behind loopback binding ---
cn=platform/ai-gateway/agentgateway/check-nodeports.sh
NODE_ARGS='n1 ["server","--kube-proxy-arg","nodeport-addresses=127.0.0.1/32"]' $cn >/dev/null 2>&1 &&
  pass "check-nodeports accepts the config.yaml form" || fail "check-nodeports accepts the config.yaml form"
NODE_ARGS='n1 ["server","--kube-proxy-arg=nodeport-addresses=127.0.0.1/32"]' $cn >/dev/null 2>&1 &&
  pass "check-nodeports accepts the --flag=value form" || fail "check-nodeports accepts the --flag=value form"
two=$'n1 ["server","--kube-proxy-arg","nodeport-addresses=127.0.0.1/32"]\nn2 ["server","--disable","traefik"]'
if msg="$(NODE_ARGS="$two" $cn 2>&1)"; then fail "check-nodeports rejects a node without the arg"
elif grep -q 'on n2 lacks' <<<"$msg" && grep -qF 'bootstrap-vm.sh' <<<"$msg"; then pass "check-nodeports rejects a node without the arg, points to bootstrap-vm.sh"
else fail "check-nodeports rejects a node without the arg, points to bootstrap-vm.sh" "$msg"; fi
NODE_ARGS='n1 ["server","--kube-proxy-arg","nodeport-addresses=0.0.0.0/0"]' $cn >/dev/null 2>&1 &&
  fail "check-nodeports rejects other addresses" || pass "check-nodeports rejects other addresses"
# --- scripts/lib/crd_schemas.py: pinned CRDs -> strict kubeconform schemas ---
crd="$tmp/crd"; mkdir -p "$crd/in"
cat >"$crd/in/crd.yaml" <<'YAML'
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata: {name: widgets.lab.test}
spec:
  group: lab.test
  names: {kind: Widget, plural: widgets}
  scope: Namespaced
  versions:
    - name: v1
      served: true
      storage: true
      schema:
        openAPIV3Schema:
          type: object
          properties:
            apiVersion: {type: string}
            kind: {type: string}
            metadata: {type: object}
            spec:
              type: object
              properties:
                size: {x-kubernetes-int-or-string: true}
                note: {type: string, nullable: true}
                addr:
                  type: object
                  properties: {type: {type: string}, value: {type: string}}
                  oneOf: [{properties: {type: {enum: [Hostname]}}}, {properties: {type: {enum: [IP]}}}]
YAML
widget() { printf 'apiVersion: lab.test/v1\nkind: Widget\nmetadata: {name: w}\nspec: %s\n' "$1"; }
kc() { kubeconform -strict -schema-location "$crd/out/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" 2>&1; }
if python3 scripts/lib/crd_schemas.py "$crd/out" <"$crd/in/crd.yaml" >/dev/null &&
  widget '{size: 3, note: null}' | kc >/dev/null && widget '{size: "50%"}' | kc >/dev/null &&
  widget '{addr: {type: Hostname, value: gw.example.com}}' | kc >/dev/null; then
  pass "crd_schemas: a valid resource passes (int-or-string, nullable, oneOf branch)"
else fail "crd_schemas: a valid resource passes (int-or-string, nullable, oneOf branch)" "$(widget '{size: 3, note: null}' | kc)"; fi
widget '{size: 3, colour: red}' | kc >/dev/null && fail "crd_schemas: an unknown field fails (strict, like the catalog)" ||
  pass "crd_schemas: an unknown field fails (strict, like the catalog)"
# A schema kept from an earlier download (check.sh's -cache) still judges, without the network.
mkdir -p "$crd/kept"
python3 -u -m http.server 0 --bind 127.0.0.1 --directory "$crd/out" >"$crd/http.log" 2>&1 & http=$!
for _ in $(seq 50); do port="$(sed -n 's/.*port \([0-9]*\).*/\1/p' "$crd/http.log")"; [[ -n "$port" ]] && break; sleep 0.1; done
kept() { NO_PROXY=127.0.0.1 kubeconform -strict -cache "$crd/kept" -schema-location "http://127.0.0.1:$port/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" 2>&1; }
widget '{size: 3}' | kept >/dev/null; first=$?
kill "$http"; wait "$http" 2>/dev/null
if ((first == 0)) && widget '{size: 3}' | kept >/dev/null && ! widget '{size: 3, colour: red}' | kept >/dev/null; then
  pass "a kept schema passes a valid resource and fails an unknown field, offline"
else fail "a kept schema passes a valid resource and fails an unknown field, offline" "$(widget '{size: 3}' | kept)"; fi

# --- platform/experience/hub-portal: field-docs.json is what the pinned kagent CRDs say ---
if fd="$(scripts/render.sh platform/agent-runtime/kagent-crds vm 2>/dev/null |
  python3 platform/experience/hub-portal/app/explain.py --field-docs Agent ModelConfig RemoteMCPServer)" &&
  [[ -n "$fd" ]] && diff -q <(echo "$fd") platform/experience/hub-portal/app/field-docs.json >/dev/null; then
  pass "hub-portal field-docs.json matches the pinned kagent CRDs"
else fail "hub-portal field-docs.json matches the pinned kagent CRDs" "regenerate it (platform/experience/hub-portal/README.md)"; fi

# --- scripts/lib/lint.py: a likely bug anywhere or a wrong type in the catalog fails; clean code passes ---
li="$tmp/lint"; mkdir -p "$li/platform/catalog" "$li/clients"
li_run() { lint_out="$(python3 scripts/lib/lint.py "$li" 2>&1)"; }
printf 'def size(names: list[str]) -> int:\n    return len(names)\n' >"$li/platform/catalog/a.py"
echo 'fs = [lambda i=i: i for i in range(3)]' >"$li/clients/b.py"
li_run && pass "lint: clean, typed code passes (control)" || fail "lint: clean, typed code passes (control)" "$lint_out"
while IFS='|' read -r file rule code; do
  cp "$li/$file" "$li/keep"; printf '%b' "$code" >>"$li/$file"
  li_run && fail "lint: $rule in $file fails" "$lint_out" ||
    { grep -q "^$file:.*$rule" <<<"$lint_out" && pass "lint: $rule in $file fails" || fail "lint: $rule in $file fails" "$lint_out"; }
  mv "$li/keep" "$li/$file"
done <<'EOF'
clients/b.py|F401|import os\n
clients/b.py|F821|print(nobody)\n
clients/b.py|B023|for i in range(3):\n    fs.append(lambda: i)\n
platform/catalog/a.py|arg-type|size(3)\n
platform/catalog/a.py|no-untyped-def|def untyped(x):\n    return x\n
EOF

# --- scripts/lib/unit_tests.py: finds every test_*.py by itself; one failing or empty suite fails the stage ---
ut="$tmp/ut"; mkdir -p "$ut/new/folder" "$ut/other"; git -C "$ut" init -q
printf 'import unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(1, %s)\n' 1 >"$ut/new/folder/test_a.py"
utout="$(python3 scripts/lib/unit_tests.py "$ut" 2>&1)" && grep -q '^ok   new/folder/test_a.py (1 tests' <<<"$utout" &&
  pass "unit_tests: a new folder's passing test runs and passes (control)" || fail "unit_tests: a new folder's passing test runs and passes (control)" "$utout"
sed 's/(1, 1)/(1, 2)/' "$ut/new/folder/test_a.py" >"$ut/other/test_b.py"
if utout="$(python3 scripts/lib/unit_tests.py "$ut" 2>&1)"; then fail "unit_tests: a failing test fails the stage" "$utout"
elif grep -q '^FAIL other/test_b.py' <<<"$utout" && grep -q '^ok   new/folder/test_a.py' <<<"$utout"; then pass "unit_tests: a failing test fails the stage"
else fail "unit_tests: a failing test fails the stage" "$utout"; fi
echo 'import unittest' >"$ut/other/test_b.py"
python3 scripts/lib/unit_tests.py "$ut" >/dev/null 2>&1 && fail "unit_tests: a file without tests fails the stage" ||
  pass "unit_tests: a file without tests fails the stage"
rm "$ut/other/test_b.py"; echo ./no-such-package >"$ut/new/folder/requirements.txt"
if utout="$(XDG_CACHE_HOME="$tmp/utcache" python3 scripts/lib/unit_tests.py "$ut" 2>&1)"; then fail "unit_tests: requirements that don't install fail the stage" "$utout"
elif grep -q 'no-such-package' <<<"$utout"; then pass "unit_tests: requirements that don't install fail the stage"
else fail "unit_tests: requirements that don't install fail the stage" "$utout"; fi

# --- deploy/verify.sh: fake kubectl, stub GitHub API + artifact, fake tree ---
if vout="$(scripts/tests/verify.sh 2>&1)"; then pass "verify agent ($(grep -c '^ok' <<<"$vout") checks)"
else fail "verify agent" "$(grep '^FAIL' <<<"$vout")"; fi
# The timer runs every minute as labverify, the run is bounded, bootstrap installs both.
grep -qx 'OnCalendar=minutely' deploy/lab-verify.timer && grep -qx 'User=labverify' deploy/lab-verify.service &&
  grep -qx 'TimeoutStartSec=15min' deploy/lab-verify.service && grep -q 'lab-verify.timer' deploy/bootstrap-vm.sh &&
  grep -q 'flock -n' deploy/verify.sh &&
  pass "lab-verify.timer: minutely, as labverify, 15 min cap, lock, installed by bootstrap" ||
  fail "lab-verify.timer: minutely, as labverify, 15 min cap, lock, installed by bootstrap"

# --- scripts/lib/code_rules.py: issue numbers anywhere; config reads and check count in smoke.py ---
cr="$tmp/cr"; mkdir -p "$cr/platform/x" "$cr/docs"
cr_run() { (cd "$cr" && python3 "$OLDPWD/scripts/lib/code_rules.py" "$@" 2>&1); }
# The rejected samples are assembled at run time, so this file passes the rules itself.
printf '# Gateway timeout (#%s): 30 s.\n' 107 >"$cr/platform/x/install.sh"
printf 'ok "%s2 GatewayClass is Accepted"\n' AC >"$cr/docs/notes.md"
# shellcheck disable=SC2016 # literal text for the rules
printf 'ok "no token -> 401"\n# Pod CIDR 10.42.0.0/16, port 8080, ${#arr[@]} items, color #ff0000.\n' >"$cr/platform/x/README.md"
crout="$(cr_run platform/x/install.sh)" && fail "code rules reject an issue number in a comment" ||
  { grep -q "issue reference" <<<"$crout" && pass "code rules reject an issue number in a comment" || fail "code rules reject an issue number in a comment" "$crout"; }
cr_run docs/notes.md >/dev/null && fail "code rules reject an AC label" || pass "code rules reject an AC label"
crout="$(cr_run platform/x/README.md)" && pass "code rules pass plain text, \${#arr[@]} and colors" || fail "code rules pass plain text" "$crout"
# shellcheck disable=SC2016 # Python text for the rules, not for this shell
printf 'img = s.out("get", "pods", "-o", "jsonpath={.items[*].spec.containers[*].image}")\n' >"$cr/platform/x/smoke.py"
crout="$(cr_run platform/x/smoke.py)" && fail "code rules reject an image read in smoke.py" ||
  { grep -q 'container image' <<<"$crout" && pass "code rules reject an image read in smoke.py" || fail "code rules reject an image read in smoke.py" "$crout"; }
printf 'np = s.get("-n", "x", "networkpolicy", "default-deny")\n' >"$cr/platform/x/smoke.py"
cr_run platform/x/smoke.py >/dev/null && fail "code rules reject a NetworkPolicy read in smoke.py" || pass "code rules reject a NetworkPolicy read in smoke.py"
# shellcheck disable=SC2016 # as above
printf 'v = s.out("get", "pod", "p", "-o", "jsonpath={.spec.containers[0].resources.limits.memory}")  # lint-ok: the default the LimitRange set\n' >"$cr/platform/x/smoke.py"
cr_run platform/x/smoke.py >/dev/null && pass "code rules accept a config read marked lint-ok" || fail "code rules accept a config read marked lint-ok"
for i in $(seq 1 61); do echo "s.check(\"check $i\", True)"; done >"$cr/platform/x/smoke.py"
mkdir -p "$cr/platform/edge/x" "$cr/tenants/acme/tools/x"
for f in platform/edge/x/smoke.py tenants/acme/tools/x/smoke.py; do
  cp "$cr/platform/x/smoke.py" "$cr/$f"
  cr_run "$f" >/dev/null && fail "code rules cover $f" || pass "code rules cover $f"
done
crout="$(cr_run platform/x/smoke.py)" && fail "code rules cap smoke.py at 60 checks" ||
  { grep -q '61 checks' <<<"$crout" && pass "code rules cap smoke.py at 60 checks" || fail "code rules cap smoke.py at 60 checks" "$crout"; }

# Actions: a tag fails however the key is spelled, a commit SHA with its tag passes.
mkdir -p "$cr/.github/workflows"
wf=.github/workflows/x.yml sha="$(printf 'a%.0s' {1..40})"
for bad in "- uses: actions/checkout@v5" "  uses: actions/checkout@v5 # $sha" "- {uses: actions/checkout@v5}" "- 'uses': actions/checkout@v5" '- {"uses":"actions/checkout@v5"}' "- uses: ./tools/y" \
  "- uses: actions/checkout@$sha" "- uses: actions/checkout@${sha:1} # v5.1.0" "- uses: docker://alpine:3"; do
  echo "      $bad" >"$cr/$wf"
  crout="$(cr_run "$wf")" || true
  grep -q "action not pinned" <<<"$crout" && pass "code rules reject '${bad:0:34}…'" || fail "code rules reject '$bad'" "$crout"
done
printf '      %s\n' "- uses: actions/checkout@$sha # v5.1.0" "  uses: a/b/sub@$sha # v1" "- uses: ./.github/actions/y" "# uses: a/b@v1" >"$cr/$wf"
crout="$(cr_run "$wf")" && pass "code rules accept an action pinned by SHA" || fail "code rules accept an action pinned by SHA" "$crout"

# PIN_TOKEN: only a job in environment pin reads it, however the expression is spelled.
# shellcheck disable=SC2016 # a GitHub expression, not for this shell
pin_wf() { # <environment line> <expression>
  printf 'on: push\njobs:\n  push:\n    runs-on: x\n%s    steps:\n      - run: x\n        env: {T: "${{ %s }}"}\n' "$1" "$2" >"$cr/$wf"
}
for good in $'    environment: pin\n' $'    environment: {name: pin}\n'; do
  pin_wf "$good" secrets.PIN_TOKEN
  crout="$(cr_run "$wf")" && pass "code rules accept PIN_TOKEN with ${good:4:-1}" || fail "code rules accept PIN_TOKEN with ${good:4:-1}" "$crout"
done
for bad in secrets.PIN_TOKEN "secrets['pin_token']" "toJSON (secrets)" "secrets[matrix.name]" "secrets.*"; do
  for env in "" $'    environment: vm\n'; do
    pin_wf "$env" "$bad"
    crout="$(cr_run "$wf")" || true
    grep -q "in job push without" <<<"$crout" && pass "code rules reject $bad with '${env:4:15}'" || fail "code rules reject $bad with '${env:4:15}'" "$crout"
  done
done
# shellcheck disable=SC2016 # a GitHub expression, not for this shell
printf 'on: push\nenv: {T: "${{ secrets.PIN_TOKEN }}"}\njobs: {push: {environment: pin}}\n' >"$cr/$wf"
crout="$(cr_run "$wf")" || true
grep -q "outside its jobs without" <<<"$crout" && pass "code rules reject PIN_TOKEN for a whole workflow" || fail "code rules reject PIN_TOKEN for a whole workflow" "$crout"
printf 'on: push\njobs: {call: {uses: ./.github/workflows/y.yml, secrets: inherit}}\n' >"$cr/$wf"
crout="$(cr_run "$wf")" || true
grep -q "in job call without" <<<"$crout" && pass "code rules reject secrets: inherit" || fail "code rules reject secrets: inherit" "$crout"
for other in secrets.PIN_TOKEN_2 "secrets['DEPLOY_HOST'] || '22'"; do
  pin_wf "" "$other"
  crout="$(cr_run "$wf")" && pass "code rules accept $other in any job" || fail "code rules accept $other in any job" "$crout"
done
rm "$cr/$wf"

# Skills: name, description and size. At the limits passes; one past each fails with its reason.
skill_of() { # <description length> <body lines> [front matter line to drop]
  mkdir -p "$cr/.claude/skills/s"
  { echo ---; echo "name: s"; printf 'description: %s\n' "$(printf 'd%.0s' $(seq "$1"))"; echo ---; seq "$2"; } |
    sed "/^${3:-none}:/d" >"$cr/.claude/skills/s/SKILL.md"
}
skill_of 400 150
crout="$(cr_run .claude/skills/s/SKILL.md)" && pass "skill lint: a skill at the limits passes" || fail "skill lint: a skill at the limits passes" "$crout"
skill_fails() { # <what> <reason>
  crout="$(cr_run .claude/skills/s/SKILL.md)" && fail "skill lint: $1 fails" ||
    { grep -q "$2" <<<"$crout" && pass "skill lint: $1 fails" || fail "skill lint: $1 fails" "$crout"; }
}
skill_of 401 150; skill_fails "an oversized description" "description of 401 characters"
skill_of 400 151; skill_fails "an oversized body" "body of 151 lines"
skill_of 40 5 name; skill_fails "no name" "no name in the front matter"
skill_of 40 5 description; skill_fails "no description" "no description in the front matter"
seq 5 >"$cr/.claude/skills/s/SKILL.md"; skill_fails "no front matter" "no YAML front matter"
printf -- '---\nname: s\ndescription: a: b\n---\nx\n' >"$cr/.claude/skills/s/SKILL.md"; skill_fails "invalid YAML" "not valid YAML"

# Model budget: each smoke that spends it claims a caller no other smoke uses.
bu="$tmp/bu"; mkdir -p "$bu/platform/a" "$bu/platform/b"
smoke_of() { printf '%s\n' "${@:2}" >"$bu/platform/$1/smoke.py"; }
bu_run() { (cd "$bu" && python3 "$OLDPWD/scripts/lib/code_rules.py" platform/a/smoke.py platform/b/smoke.py 2>&1); }
smoke_of a 'BUDGET_USER = "u-a"' 'ask("spend 20 tokens")'
smoke_of b 'BUDGET_USER = "u-b"' 'ask("spend 20 tokens")'
crout="$(bu_run)" && pass "budget users: one per component passes (control)" || fail "budget users: one per component passes (control)" "$crout"
smoke_of b 'BUDGET_USER = "u-a"'
crout="$(bu_run)" || true; grep -q 'platform/b/smoke.py: BUDGET_USER u-a is already claimed by platform/a/smoke.py' <<<"$crout" &&
  pass "budget users: two components claiming one user fail" || fail "budget users: two components claiming one user fail" "$crout"
smoke_of b 'ct.mint("u-a")'
crout="$(bu_run)" || true; grep -q 'platform/b/smoke.py: uses u-a' <<<"$crout" &&
  pass "budget users: using another component's user fails" || fail "budget users: using another component's user fails" "$crout"
smoke_of b 'ask("spend 20 tokens")'
crout="$(bu_run)" || true; grep -q 'platform/b/smoke.py: spends model budget without' <<<"$crout" &&
  pass "budget users: spending without a claim fails" || fail "budget users: spending without a claim fails" "$crout"

# --- slice_rules.py: a read inside another slice fails; contracts and a stated reason pass ---
(
  sr="$tmp/sr"; ok=0
  mkdir -p "$sr"/platform/{edge/gw/flux,identity/kc,catalog} "$sr"/tenants/acme/tools/x
  echo '{"_generated": "by platform/catalog/x.py from tenants/"}' >"$sr/platform/identity/kc/gen.json"
  echo '{}' >"$sr/platform/identity/kc/own.json"
  try() { # <file> <text>: exit code of the rules on that file
    printf '%s\n' "$2" >"$sr/$1"; (cd "$sr" && python3 "$OLDPWD/scripts/lib/slice_rules.py" "$1")
  }
  bad() { [[ "$(try "$@" 2>&1)" == "$1:"*": reads "* ]] || { echo "no finding: $1: $2"; ok=1; }; }
  good() { try "$@" || { echo "fails: $1: $2"; ok=1; }; }
  bad platform/edge/gw/smoke.py 'x = open("platform/identity/kc/own.json")'
  bad platform/edge/gw/install.sh '../../identity/kc/check.sh'
  bad platform/edge/gw/smoke.py 'x = os.path.join(HERE, "..", "..", "identity", "kc", "own.json")'
  bad platform/edge/gw/smoke.py 'x = os.path.join(ROOT, "platform", "identity", "kc", "own.json")'
  bad platform/edge/gw/smoke.py 'x = ROOT / "tenants" / "acme" / "roles.yaml"'
  bad tenants/acme/tools/x/kustomization.yaml 'resources: [../../../../platform/edge/gw/manifests]'
  bad platform/edge/gw/install.sh '../../identity/kc/check.sh # slice-ok:'
  # shellcheck disable=SC2016 # shell text for the rules
  for l in 'cat "$ROOT/platform/identity/kc/own.json"' 'cat "$ROOT"/platform/identity/kc/own.json' 'cat ${ROOT}/platform/identity/kc/own.json' \
    'cat "$(git rev-parse --show-toplevel)/platform/identity/kc/own.json"' 'cat "$HERE/../../identity/kc/own.json"' \
    'cat ./platform/identity/kc/own.json' 'cat "platform/identity/$n/own.json"' 'kubectl apply -k ../../identity/kc'; do bad platform/edge/gw/install.sh "$l"; done
  for l in 'open(f"{ROOT}/platform/identity/kc/own.json")' 'open(ROOT + "/platform/identity/kc/own.json")' \
    'ROOT / "platform/identity" / "kc" / "own.json"' 'ROOT.joinpath("platform", "identity", "kc", "own.json")' \
    'os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "identity", "kc", "own.json")' \
    $'os.path.join(ROOT, "platform",\n    "identity", "kc", "own.json")' 'x = " # "; open("platform/identity/kc/own.json")' \
    '"""doc"""; open("platform/identity/kc/own.json")' 'x = "slice-ok: no"; open("platform/identity/kc/own.json")' \
    'open("tenants/acme/agents/inventory.yaml")' 'glob("tenants/acme/tools/*.yaml")' 'open("tenants/acme/agents/prompts/helper.md")' \
    $'# notes.json is generated by platform/catalog/x.py\nopen("tenants/acme/roles.yaml")'; do bad platform/edge/gw/smoke.py "$l"; done
  bad platform/edge/gw/app.yaml 'path: ./platform/identity/kc/manifests'
  bad platform/edge/gw/Dockerfile 'COPY platform/identity/kc/own.json ./'
  mkdir -p "$sr/platform/edge/gw/manifests/flux"
  bad platform/edge/gw/manifests/flux/x.yaml 'path: platform/identity/kc/own.json'
  good platform/edge/gw/smoke.py 'get("https://example.com/blob/main/platform/identity/kc/own.json", "/api/v1/namespaces/platform/pods/x")'
  good platform/edge/gw/deps 'platform/identity/kc'
  good platform/edge/gw/flux/sync.yaml 'path: ./platform/identity/kc/manifests'
  good platform/edge/gw/README.md 'see platform/identity/kc/own.json'
  good platform/edge/gw/smoke.py 'x = open("platform/identity/kc/gen.json")'
  good platform/edge/gw/smoke.py 'x = os.path.join(ROOT, "platform", "catalog", "mcp.py")'
  good platform/edge/gw/smoke.py 'k("-n", "platform", "get", "httproutes", "-o", "json")'
  good platform/edge/gw/smoke.py 'x = open("platform/edge/other/y.json")  # platform/identity/kc/own.json'
  good platform/edge/gw/smoke.py '"""Like platform/identity/kc/own.json."""'
  good platform/edge/gw/install.sh 'echo "install platform/identity/kc first"'
  good platform/edge/gw/install.sh '../../identity/kc/check.sh # slice-ok: one shared check'
  good platform/edge/gw/install.sh $'# slice-ok: one shared check\n../../identity/kc/check.sh \\\n  --now'
  good platform/catalog/gen.py 'x = open("tenants/acme/roles.yaml")'
  exit "$ok"
) && pass "slice_rules: a read inside another slice fails; contracts and a stated reason pass" ||
  fail "slice_rules: a read inside another slice fails; contracts and a stated reason pass"

# --- flux_gave_up: stop waiting only when Flux gave up on our reconcile at our revision ---
(
  # shellcheck source=scripts/lib/flux.sh
  source scripts/lib/flux.sh
  ok=0
  flux_gave_up False HealthCheckFailed T "x@sha256:a" T "@sha256:a" || ok=1  # e.g. a fresh e2e object's first attempt
  flux_gave_up False BuildFailed T "x@sha256:a" T "@sha256:a" || ok=1
  flux_gave_up False ReconciliationFailed T "x@sha256:a" T "@sha256:a" && ok=1  # apply error: may pass soon
  flux_gave_up False DependencyNotReady T "x@sha256:a" T "@sha256:a" && ok=1
  flux_gave_up Unknown Progressing T "x@sha256:a" T "@sha256:a" && ok=1          # still working: slow, not failed
  flux_gave_up False HealthCheckFailed OLD "x@sha256:a" T "@sha256:a" && ok=1    # an earlier attempt's failure
  flux_gave_up False HealthCheckFailed T "x@sha256:old" T "@sha256:a" && ok=1    # an older revision's failure
  exit "$ok"
) && pass "flux_gave_up: health check or build failed on our attempt stops; slow, retried or stale doesn't" ||
  fail "flux_gave_up: health check or build failed on our attempt stops; slow, retried or stale doesn't"

# --- automerge.sh: which head branches Automerge may merge ---
(
  # shellcheck source=scripts/lib/automerge.sh
  source scripts/lib/automerge.sh
  ok=0
  for b in claude/268-x portal/agent-budget-20261208-1-ab12; do automerge_branch "$b" false || ok=1; done
  for b in feature/x main claude portal/ claude// xportal/a renovate/github-actions dependabot/npm/x; do automerge_branch "$b" false && ok=1; done
  automerge_branch portal/a true && ok=1  # a fork's branch of the same name
  exit "$ok"
) && pass "automerge_branch: this repo's claude/ and portal/ PRs merge; other prefixes and forks don't" ||
  fail "automerge_branch: this repo's claude/ and portal/ PRs merge; other prefixes and forks don't"

# --- guarded.sh: which changed paths wait for the owner ---
(
  # shellcheck source=scripts/lib/guarded.sh
  source scripts/lib/guarded.sh
  ok=0
  for f in docs/flows.yaml tenants/contoso/roles.yaml tenants/contoso/agents/contoso-coder.yaml tenants/contoso/tools/github.yaml platform/tools/x/mcp-server.yaml tenants/acme/systems/x/mcp-server.yaml infra/k3s/manifests/network-policies.yaml infra/k3s/manifests/lab-smoke.yaml \
    infra/k3s/manifests/namespaces.yaml platform/x/manifests/network-policies.yaml platform/guardrails/manifests/rules.yaml platform/mcp-gateway/manifests/tool-allowlist.yaml \
    .github/workflows/ci.yml renovate.json .claude/settings.json CLAUDE.md docs/adr/0047-x.md deploy/verify.sh clusters/vm/lab-root.yaml \
    platform/x/flux/sync.yaml platform/x/policy-exemptions scripts/check.sh scripts/lib/guarded.sh \
    platform/edge/x/flux/sync.yaml platform/edge/x/manifests/network-policies.yaml platform/edge/x/policy-exemptions \
    tenants/acme/tools/x/flux/sync.yaml tenants/acme/tools/x/manifests/network-policies.yaml platform/delivery/flux/README.md \
    platform/delivery/flux/e2e/source.yaml platform/ai-gateway/guardrails/manifests/rules.yaml \
    platform/ai-gateway/mcp-gateway/manifests/tool-allowlist.yaml platform/identity/keycloak/manifests/realms/{contoso,agents}.json \
    platform/identity/keycloak/manifests/realms/lab-admin.json infra/k3s/manifests/flux/e2e/x.yaml \
    platform/delivery/flux/manifests/flux/e2e/x.yaml platform/delivery/flux/e2e/flux/e2e/x.yaml platform/x/flux/flux/e2e/x.yaml \
    platform/x/flux/e2e/flux/e2e/x.yaml platform/flux/README.md platform/keycloak/manifests/realms/contoso.json platform/keycloak/manifests/realms/lab-admin.json \
    platform/x/manifests/flux/e2e/policy-exemptions platform/x/app/flux/e2e/policy-exemptions \
    $'.claude/agents/\xff.md' $'platform/\xff/flux/sync.yaml' '"platform/a\"b/policy-exemptions"' '"tenants/contoso/tools/a\"b.yaml"'; do
    [[ "$(printf 'README.md\n%s\n' "$f" | guarded_paths)" == "$f" ]] || { echo "not guarded: $f"; ok=1; }
  done
  for f in docs/flows.yaml.md tenants/contoso/agents/skills/x/SKILL.md tenants/contoso/agents/inventory.yaml docs/x.md docs/adr/0029-x.md platform/catalog/mcp.py tenants/contoso/roles.yaml.md platform/x/e2e/network-policies.yaml \
    platform/x/flux/e2e/kustomization.yaml platform/x/manifests/x.yaml platform/edge/x/flux/e2e/kustomization.yaml \
    tenants/acme/tools/x/flux/e2e/kustomization.yaml platform/edge/x/manifests/x.yaml scripts/tests/run.sh docs/tenants/contoso/tools/x.yaml \
    tenants/contoso/tools/x/app/server.py tenants/contoso/agents/x.md; do
    [[ -z "$(guarded_paths <<<"$f")" ]] || { echo "guarded: $f"; ok=1; }
  done
  exit "$ok"
) && pass "guarded_paths: automation and authorization paths wait for the owner; skills, docs and app manifests don't" ||
  fail "guarded_paths: automation and authorization paths wait for the owner; skills, docs and app manifests don't"

# --- guarded.sh: which changed paths make PR e2e run the smoke ---
(
  # shellcheck source=scripts/lib/guarded.sh
  source scripts/lib/guarded.sh
  ok=0
  for f in docs/flows.yaml tenants/contoso/roles.yaml tenants/contoso/agents/contoso-coder.yaml tenants/contoso/tools/github.yaml platform/tools/x/mcp-server.yaml tenants/acme/systems/x/mcp-server.yaml \
    infra/k3s/manifests/namespaces.yaml platform/edge/x/manifests/network-policies.yaml tenants/acme/tools/x/manifests/network-policies.yaml \
    platform/identity/keycloak/manifests/realms/{contoso,agents}.json platform/ai-gateway/guardrails/manifests/rules.yaml \
    platform/ai-gateway/mcp-gateway/manifests/tool-allowlist.yaml; do
    [[ "$(printf 'README.md\n%s\n' "$f" | authorization_paths)" == "$f" ]] || { echo "no smoke: $f"; ok=1; }
  done
  for f in README.md scripts/e2e.sh scripts/lib/guarded.sh .github/workflows/ci.yml CLAUDE.md clusters/vm/lab-root.yaml \
    platform/edge/x/flux/sync.yaml platform/edge/x/policy-exemptions platform/edge/x/manifests/x.yaml platform/identity/keycloak/manifests/realms/lab-admin.json \
    tenants/contoso/agents/inventory.yaml tenants/contoso/agents/skills/x/SKILL.md platform/experience/hub-portal/app/server.py; do
    [[ -z "$(authorization_paths <<<"$f")" ]] || { echo "smoke: $f"; ok=1; }
  done
  exit "$ok"
) && pass "authorization_paths: roles, tools, agents, NetworkPolicies, realms and rules run the PR smoke; automation and apps don't" ||
  fail "authorization_paths: roles, tools, agents, NetworkPolicies, realms and rules run the PR smoke; automation and apps don't"

# --- automerge.sh: which changed paths need the eval gate ---
(
  # shellcheck source=scripts/lib/automerge.sh
  source scripts/lib/automerge.sh
  ok=0
  for f in tenants/contoso/agents/contoso-assistant.yaml platform/agentgateway/manifests/eval.yaml \
    platform/ai-gateway/mcp-gateway/install.sh platform/ai-gateway/agentgateway/values.yaml tenants/contoso/evals/judge/judge.py \
    platform/catalog/mcp.py tenants/contoso/tools/github.yaml platform/tools/x/mcp-server.yaml tenants/acme/systems/x/mcp-server.yaml tenants/contoso/roles.yaml tenants/contoso/workflows/x.yaml \
    tenants/contoso/agents/jira-digest/manifests/agent.yaml; do printf 'README.md\n%s\n' "$f" | eval_gated || ok=1; done
  for f in README.md tenants/contoso/systems/contoso-hr/app/server.py docs/tenants/contoso/agents/x.md tenants/contoso/tools/x/app/server.py clients/lab/lab.py platform/agentgateway-x/a \
    .github/workflows/ci.yml; do printf '%s\n' "$f" | eval_gated && ok=1; done
  eval_gated </dev/null && ok=1
  exit "$ok"
) && pass "eval_gated: catalog, agent, tool, gateway and evals changes run the evals; others don't" ||
  fail "eval_gated: catalog, agent, tool, gateway and evals changes run the evals; others don't"

# --- automerge.sh: which image workflows a merge starts ---
(
  # shellcheck source=scripts/lib/automerge.sh
  source scripts/lib/automerge.sh
  ok=0; seen=0
  for f in .github/workflows/*-image.yml; do
    wf="${f##*/}"; seen=$((seen + 1))
    # The workflow's own path is left out: a PR that changes .github/ is never automerged.
    paths="$(sed -n '/^    paths:/,/^  workflow_dispatch/s/^      - //p' "$f" | grep -v '^\.github/')"
    [[ -n "$paths" ]] || { echo "$wf: no push paths"; ok=1; }
    while read -r p; do
      for sample in "${p/%\*\*/x/y.py}" "${p/%\*\*/Dockerfile}"; do
        [[ "$(image_workflows <<<"$sample")" == "$wf" ]] || { echo "$wf: $sample doesn't start it alone"; ok=1; }
      done
    done <<<"$paths"
  done
  ((seen > 0)) || ok=1
  # Past the first 100 files of a long list too.
  [[ "$({ seq 1 150; echo platform/experience/hub-portal/app/server.py; } | image_workflows)" == hub-portal-image.yml ]] || ok=1
  [[ -z "$(printf '%s\n' README.md platform/experience/hub-portal/README.md platform/experience/hub-portal/manifests/hub-portal.yaml.bak x/platform/tools/web-search/app/a | image_workflows)" ]] || ok=1
  exit "$ok"
) && pass "image_workflows: each image workflow's push paths start it, wherever they are in the list; others don't" ||
  fail "image_workflows: each image workflow's push paths start it, wherever they are in the list; others don't"

# --- automerge.sh: PRs Automerge leaves to the owner, whatever Guard says ---
(
  # shellcheck source=scripts/lib/automerge.sh
  source scripts/lib/automerge.sh
  # shellcheck source=scripts/lib/guarded.sh
  source scripts/lib/guarded.sh
  ok=0
  held() { [[ -n "$(printf 'README.md\n%s\n' "$2" | owner_hold "$1" 2 2)" ]]; }
  held true .github/workflows/guard.yml || ok=1
  held false .github/workflows/guard.yml || ok=1
  held false tenants/contoso/roles.yaml || ok=1
  held "" tenants/contoso/roles.yaml || ok=1
  held "set through the app claude, not by the owner" tenants/contoso/roles.yaml || ok=1
  held true tenants/contoso/roles.yaml && ok=1
  held false tenants/contoso/agents/skills/x/SKILL.md && ok=1
  [[ -n "$(owner_hold true 0 0 </dev/null)" && -n "$(owner_hold true 3001 3000 <<<README.md)" && -n "$(owner_hold true "" "" <<<README.md)" ]] || ok=1
  exit "$ok"
) && pass "owner_hold: .github/ is the owner's to merge, guarded paths need human-approved, a cut-off file list is held; skills merge" ||
  fail "owner_hold: .github/ is the owner's to merge, guarded paths need human-approved, a cut-off file list is held; skills merge"

# --- guarded.sh: whose human-approved counts ---
(
  # shellcheck source=scripts/lib/guarded.sh
  source scripts/lib/guarded.sh
  ok=0
  # <id> <labeled|unlabeled> <login> <app's slug, or null> [label]: fields of a GitHub issue event
  event() {
    jq -nc --argjson id "$1" --arg e "$2" --arg who "$3" --arg app "$4" --arg l "${5:-human-approved}" \
      '{id: $id, event: $e, actor: {login: $who}, label: {name: $l},
        performed_via_github_app: (if $app == "null" then null else {slug: $app} end)}'
  }
  counts() { [[ "$(owner_approved owner)" == true ]] || { echo "doesn't count: $1"; ok=1; }; }
  refused() { local a; a="$(owner_approved owner)"; [[ -n "$a" && "$a" != true ]] || { echo "counts: $1"; ok=1; }; }
  counts "the owner's" < <(event 1 labeled owner claude needs-human; event 2 labeled owner null; event 3 labeled owner claude hold)
  counts "the app's, replaced by the owner's" < <(event 1 labeled owner claude; event 2 unlabeled 'github-actions[bot]' github-actions; event 3 labeled owner null)
  refused "the owner's login through an app" < <(event 1 labeled owner claude)
  refused "another login" < <(event 1 labeled someone null)
  refused "removed, then set by an app" < <(event 1 labeled owner null; event 2 unlabeled owner claude; event 3 labeled owner claude)
  refused "newest first" < <(event 3 labeled owner claude; event 2 unlabeled owner claude; event 1 labeled owner null)
  refused "removed" < <(event 1 labeled owner null; event 2 unlabeled owner null)
  refused "another label" < <(event 1 labeled owner null needs-human)
  refused "no app field" < <(event 1 labeled owner null | jq -c 'del(.performed_via_github_app)')
  refused "no events" </dev/null
  refused "not JSON" <<<"HTTP 502"
  sleep() { :; }
  export GITHUB_REPOSITORY=owner/repo
  gh() { event 1 labeled owner null; }
  [[ "$(owner_approval 7)" == true ]] || { echo "read from GitHub: not counted"; ok=1; }
  gh() { event 1 labeled owner null; return 1; }
  [[ "$(owner_approval 7)" != true ]] || { echo "a failed read counts"; ok=1; }
  exit "$ok"
) && pass "owner_approved: human-approved counts only when the owner set it last, not through an app; unreadable doesn't" ||
  fail "owner_approved: human-approved counts only when the owner set it last, not through an app; unreadable doesn't"

# --- dashboard_fields.py: a dashboard field the access log stops emitting fails the check ---
cp platform/ai-gateway/agentgateway/manifests/tracing.yaml "$tmp/tracing-same.yaml"
python3 scripts/lib/dashboard_fields.py --policy "$tmp/tracing-same.yaml" >/dev/null &&
  pass "dashboard_fields: a copy of the policy passes (control)" || fail "dashboard_fields: a copy of the policy passes (control)"
sed 's/- name: decision$/- name: verdict/' platform/ai-gateway/agentgateway/manifests/tracing.yaml >"$tmp/tracing.yaml"
out="$(python3 scripts/lib/dashboard_fields.py --policy "$tmp/tracing.yaml")"
grep -q "queries \`decision\`" <<<"$out" &&
  pass "dashboard_fields: an attribute renamed in the policy fails the check" ||
  fail "dashboard_fields: an attribute renamed in the policy fails the check" "$out"
collector=platform/observability/observability/values.yaml
for off in container.memory.working_set k8s.pod.name; do
  sed "s/^\( *$off: {enabled: \)true/\1false/" "$collector" >"$tmp/collector.yaml"
  out="$(python3 scripts/lib/dashboard_fields.py --collector "$tmp/collector.yaml")"
  grep -q "queries \`${off//./_}.*the collector" <<<"$out" && pass "dashboard_fields: $off switched off in the collector fails the check" ||
    fail "dashboard_fields: $off switched off in the collector fails the check" "$out"
done

# --- image_tags.py: image code without a tag bump fails; tests, a bump or a digest-only pin don't ---
files() { printf '%s\n' "$@"; }
manifest='{"filename":"platform/demo/manifests/demo.yaml","patch":"@@ -1 +1 @@\n-          image: ghcr.io/xmunozdev/demo:0.1.0@sha256:aa\n+          image: ghcr.io/xmunozdev/demo:@TAG@"}'
code='{"filename":"platform/demo/app/server.py"}'
out="$(files "$code" | python3 scripts/lib/image_tags.py)"
[[ $? -ne 0 && "$out" == demo:* ]] && pass "image_tags: app code without a manifest change fails" ||
  fail "image_tags: app code without a manifest change fails" "$out"
files "$code" "${manifest/@TAG@/0.1.0@sha256:bb}" | python3 scripts/lib/image_tags.py >/dev/null &&
  fail "image_tags: the same tag with a new digest fails" || pass "image_tags: the same tag with a new digest fails"
files "$code" "${manifest/@TAG@/0.2.0}" | python3 scripts/lib/image_tags.py >/dev/null &&
  pass "image_tags: app code with a bumped tag passes (control)" || fail "image_tags: app code with a bumped tag passes (control)"
sliced() { sed 's|platform/demo/|platform/experience/demo/|'; }
files "$code" | sliced | python3 scripts/lib/image_tags.py >/dev/null &&
  fail "image_tags: a sliced component's code needs a bump" || pass "image_tags: a sliced component's code needs a bump"
files "$code" "${manifest/@TAG@/0.2.0}" | sliced | python3 scripts/lib/image_tags.py >/dev/null &&
  pass "image_tags: a sliced component with a bumped tag passes (control)" || fail "image_tags: a sliced component with a bumped tag passes (control)"
echo '{"filename":"platform/catalog/mcp.py"}' | python3 scripts/lib/image_tags.py >/dev/null &&
  fail "image_tags: a catalog file the image copies needs a bump" || pass "image_tags: a catalog file the image copies needs a bump"
files '{"filename":"platform/demo/app/test_server.py"}' '{"filename":"platform/demo/README.md"}' | python3 scripts/lib/image_tags.py >/dev/null &&
  pass "image_tags: tests and docs need no bump" || fail "image_tags: tests and docs need no bump"
files "${manifest/@TAG@/0.1.0@sha256:bb}" | python3 scripts/lib/image_tags.py >/dev/null &&
  pass "image_tags: a pin PR (manifest only) passes" || fail "image_tags: a pin PR (manifest only) passes"

echo
((fails == 0)) && echo "self-tests: all passed" || echo "self-tests: $fails failed"
exit $((fails > 0))
