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
[[ "$(smoke_plan targets platform/c | tr '\n' ' ')" == "skip infra/a skip platform/b smoke platform/c " ]] &&
  pass "smoke_plan smokes targets, skips deps" || fail "smoke_plan smokes targets, skips deps" "$(smoke_plan targets platform/c)"
[[ "$(smoke_plan all platform/c | tr '\n' ' ')" == "smoke infra/a smoke platform/b smoke platform/c " ]] &&
  pass "smoke_plan all smokes everything" || fail "smoke_plan all smokes everything"

# flux_managed (#136 AC8): only components listed as ../../../<c>/flux in clusters/vm/components
mkdir -p "$repo/clusters/vm/components"
printf 'resources:\n  - ../../../platform/b/flux\n  # - ../../../platform/c/flux\n' >"$repo/clusters/vm/components/kustomization.yaml"
flux_managed platform/b && ! flux_managed platform/c && ! flux_managed platform/d && ! flux_managed platform &&
  pass "flux_managed: listed component yes; commented, unlisted or prefix no" || fail "flux_managed: listed yes, others no"
# flux_order (#138): platform/flux right after its deps when a Flux-managed component is in the set
mkdir -p "$repo/platform/flux"; touch "$repo/platform/flux/install.sh"; echo infra/a >"$repo/platform/flux/deps"
[[ "$(flux_order platform/c | tr '\n' ' ')" == "infra/a platform/flux platform/b platform/c " &&
  "$(flux_order platform/d | tr '\n' ' ')" == "platform/d " ]] &&
  pass "flux_order: platform/flux first when needed, absent otherwise" ||
  fail "flux_order: platform/flux first when needed, absent otherwise" "$(flux_order platform/c | tr '\n' ' ')"
rm -r "$repo/platform/flux"
rm -r "$repo/clusters"
flux_managed platform/b && fail "flux_managed: no clusters/vm -> no" || pass "flux_managed: no clusters/vm -> no"

# --- e2e.sh selection without a cluster (#94): E2E_DRY_RUN prints installs and smoke decisions ---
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
e2eout="$(e2e --all)"; [[ "$(plan_of "$e2eout" | sed 's/install[^;]*;//g')" == "smoke infra/a;smoke platform/b;smoke platform/c;smoke platform/d;" ]] &&
  pass "e2e --all: every component smoked" || fail "e2e --all: every component smoked" "$e2eout"
[[ ! -e "$repo/stub-calls" ]] && pass "e2e dry run never touches k3d/kubectl" || fail "e2e dry run never touches k3d/kubectl" "$(cat "$repo/stub-calls")"
if e2eout="$(DRY='' E2E_FORCE_FAIL=1 e2e --all)"; then fail "E2E_FORCE_FAIL exits 1" "$e2eout"
elif grep -q '^FAIL forced' <<<"$e2eout" && [[ ! -e "$repo/stub-calls" ]]; then pass "E2E_FORCE_FAIL exits 1 with a FAIL line, before the cluster"
else fail "E2E_FORCE_FAIL exits 1 with a FAIL line, before the cluster" "$e2eout"; fi

# --reuse (#153): the kept cluster only; stubs answer as if it exists while $repo/kept does.
rm -f "$repo/stub-calls"
# shellcheck disable=SC2016 # the stub expands $0 and $* itself
printf '#!/bin/sh\necho "$0 $*" >>"%s/stub-calls"\n[ -e "%s/kept" ]\n' "$repo" "$repo" >"$repo/stubbin/k3d"
cp "$repo/stubbin/k3d" "$repo/stubbin/kubectl"
touch "$repo/kept"
e2eout="$(GITHUB_ACTIONS='' e2e --reuse platform/c/)" # a local run, also when the self-tests run in CI
[[ "$(plan_of "$e2eout")" == "install platform/c;smoke platform/c;" ]] && ! grep -q 'cluster create\|registry create' "$repo/stub-calls" &&
  pass "#153 AC1 e2e --reuse: no cluster, no deps; installs and smokes only the target" ||
  fail "#153 AC1 e2e --reuse: no cluster, no deps; installs and smokes only the target" "$e2eout"
rm "$repo/kept"; s0=$SECONDS
if e2eout="$(GITHUB_ACTIONS='' DRY='' e2e --reuse platform/c)"; then fail "#153 AC3 e2e --reuse without a kept cluster fails" "$e2eout"
elif [[ "$e2eout" == *"E2E_KEEP=1"* && -z "$(plan_of "$e2eout")" ]] && ((SECONDS - s0 < 5)); then
  pass "#153 AC3 e2e --reuse without a kept cluster fails fast, naming E2E_KEEP=1"
else fail "#153 AC3 e2e --reuse without a kept cluster fails fast, naming E2E_KEEP=1" "$e2eout"; fi
touch "$repo/kept"; rm -f "$repo/stub-calls"
e2eout="$(GITHUB_ACTIONS=true DRY='' e2e --reuse platform/c)"
[[ $? == 2 && "$e2eout" == *"local runs only"* && ! -e "$repo/stub-calls" ]] &&
  pass "#153 AC4 e2e --reuse refused in CI (GITHUB_ACTIONS=true)" || fail "#153 AC4 e2e --reuse refused in CI (GITHUB_ACTIONS=true)" "$e2eout"
rm -f "$repo/kept" "$repo/stub-calls"

rm "$repo/platform/b/values.yaml"
[[ -z "$(changed_components "$base")" ]] && pass "no change, no components" || fail "no change, no components"

# e2e (#138): a Flux-managed component pulls in platform/flux right after infra/k3s, and
# infra/k3s is installed again once Flux is up (that hands it over to Flux).
mkdir -p "$repo/infra/k3s" "$repo/platform/flux" "$repo/clusters/vm/components"
touch "$repo/infra/k3s/install.sh" "$repo/platform/flux/install.sh"; echo infra/k3s >"$repo/platform/flux/deps"
printf 'resources:\n  - ../../../infra/k3s/flux\n  - ../../../platform/b/flux\n' >"$repo/clusters/vm/components/kustomization.yaml"
e2eout="$(e2e platform/b)"
[[ "$(plan_of "$e2eout")" == "install infra/k3s;install platform/flux;install infra/k3s;install infra/a;install platform/b;install infra/k3s again;install platform/flux again;install infra/a again;install platform/b again;skip smoke infra/a (dependency);smoke platform/b;" ]] &&
  pass "e2e Flux-managed component: platform/flux after infra/k3s, infra/k3s handed over" ||
  fail "e2e Flux-managed component: platform/flux after infra/k3s, infra/k3s handed over" "$e2eout"
rm -r "$repo/infra/k3s" "$repo/platform/flux" "$repo/clusters"

# --- scripts/lib/flux_check.py (#138 AC1, AC3): dependsOn = deps, prune annotation ---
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
sync ', wait: true'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"dependsOn [] must equal the deps of platform/b"* ]] && pass "flux_check: dependsOn missing a dep fails" ||
  fail "flux_check: dependsOn missing a dep fails" "$fco"
sync ', dependsOn: [{name: infra-a}], wait: true'; ns ''
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"Namespace/b (in platform/b/manifests): Namespaces, CRDs and PVCs need"* ]] &&
  pass "flux_check: Namespace without prune: disabled fails" || fail "flux_check: Namespace without prune: disabled fails" "$fco"
ns ', annotations: {kustomize.toolkit.fluxcd.io/prune: disabled}'
# #139: wait: false only with healthChecks.
sync ', dependsOn: [{name: infra-a}], wait: false'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)"
[[ $? == 1 && "$fco" == *"needs wait: true, or wait: false with healthChecks"* ]] &&
  pass "flux_check: wait: false without healthChecks fails" || fail "flux_check: wait: false without healthChecks fails" "$fco"
sync ', dependsOn: [{name: infra-a}], wait: false, healthChecks: [{kind: Deployment, name: x, namespace: b}]'
fco="$(python3 scripts/lib/flux_check.py "$fc" 2>&1)" && pass "flux_check: wait: false with healthChecks passes" ||
  fail "flux_check: wait: false with healthChecks passes" "$fco"
# #139 AC4: postBuild substitutes only its ${var}s; $$ (mangled to $) fails, $${…} and disabled pass.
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
# #141 AC7: a PVC without prune: disabled fails. AC3: an object of a listed component's e2e/ on the VM fails.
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

# --- deploy/k3s-config.sh (#51 AC1): write once, then no change; replace a different file, keep a backup ---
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
# --- deploy/firewall.sh (#59): retries ufw, never ends with the firewall off ---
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
# --- platform/agentgateway/check-nodeports.sh (#51): the NodePort is applied only behind loopback binding ---
cn=platform/agentgateway/check-nodeports.sh
NODE_ARGS='n1 ["server","--kube-proxy-arg","nodeport-addresses=127.0.0.1/32"]' $cn >/dev/null 2>&1 &&
  pass "check-nodeports accepts the config.yaml form" || fail "check-nodeports accepts the config.yaml form"
NODE_ARGS='n1 ["server","--kube-proxy-arg=nodeport-addresses=127.0.0.1/32"]' $cn >/dev/null 2>&1 &&
  pass "check-nodeports accepts the --flag=value form" || fail "check-nodeports accepts the --flag=value form"
two=$'n1 ["server","--kube-proxy-arg","nodeport-addresses=127.0.0.1/32"]\nn2 ["server","--disable","traefik"]'
if msg="$(NODE_ARGS="$two" $cn 2>&1)"; then fail "check-nodeports rejects a node without the arg"
elif grep -q 'on n2 lacks' <<<"$msg" && grep -qF '#52' <<<"$msg"; then pass "check-nodeports rejects a node without the arg, points to #52"
else fail "check-nodeports rejects a node without the arg, points to #52" "$msg"; fi
NODE_ARGS='n1 ["server","--kube-proxy-arg","nodeport-addresses=0.0.0.0/0"]' $cn >/dev/null 2>&1 &&
  fail "check-nodeports rejects other addresses" || pass "check-nodeports rejects other addresses"
# --- deploy/deploy.sh (#141 AC6): with every component Flux-managed, a VM deploy applies nothing ---
# A release with the real deploy.sh, libs and clusters/vm/components, and every real component as a
# stub whose install.sh/smoke.sh only record themselves. Fake kubectl/helm record every call and
# answer as a VM where Flux applies itself and everything else (flux-system Ready, lab at the sha).
dp="$tmp/deploy"; rel="$dp/home/releases/0123456"; mkdir -p "$rel/scripts" "$rel/clusters/vm" "$dp/home/bin" "$dp/bin"
cp -r deploy "$rel/"; cp -r scripts/lib "$rel/scripts/"; cp scripts/install-tools.sh scripts/e2e.sh "$rel/scripts/"
cp -r clusters/vm/components "$rel/clusters/vm/"
mapfile -t dcomps < <(LAB_ROOT="$PWD" bash -c 'source scripts/lib/components.sh; list_components' | grep -v '^scripts/tests/')
for c in "${dcomps[@]}"; do
  mkdir -p "$rel/$c"; [[ -f "$c/deps" ]] && cp "$c/deps" "$rel/$c/"
  # shellcheck disable=SC2016 # $DEPLOY_CALLS expands in the stub
  for s in install smoke; do printf '#!/usr/bin/env bash\necho "%s %s" >>"$DEPLOY_CALLS"\n' "$s" "$c" >"$rel/$c/$s.sh"; done
  chmod +x "$rel/$c/install.sh" "$rel/$c/smoke.sh"
done
cp platform/agentgateway/check-nodeports.sh "$rel/platform/agentgateway/"
k3s_pin="$(sed -n 's/^K3S_IMAGE="rancher\/k3s:\(v[^"]*\)".*/\1/p' scripts/e2e.sh | tr - +)"
cat >"$dp/bin/kubectl" <<EOF
#!/usr/bin/env bash
echo "kubectl \$*" >>"\$DEPLOY_CALLS"
case "\$*" in
  *"version --client"*) echo "Client Version: $(sed -n 's/^KUBECTL_VERSION=//p' scripts/install-tools.sh)" ;;
  *"version -o json"*) echo '{"serverVersion": {"gitVersion": "$k3s_pin"}}' ;;
  *"get crd kustomizations"*) ;;
  *"annotate --overwrite kustomization/flux-system reconcile.fluxcd.io/requestedAt="*) t="\${*: -1}"; echo "\${t#*=}" >"\$DEPLOY_TOKEN" ;;
  *annotate*) ;;
  *"-n flux-system rollout status deployment/"*) echo "rolled out" ;;
  *"get gitrepository lab"*) echo "main@sha1:0123456" ;;
  *"get kustomization flux-system"*lastHandledReconcileAt*) echo "True 1/1 \$(cat "\$DEPLOY_TOKEN" 2>/dev/null) main@sha1:0123456" ;;
  *"get kustomization flux-system"*) echo "\$FLUX_SYSTEM_READY" ;;
  *) echo "fake kubectl: unexpected call: \$*" >&2; exit 1 ;;
esac
EOF
cat >"$dp/bin/helm" <<EOF
#!/usr/bin/env bash
echo "helm \$*" >>"\$DEPLOY_CALLS"
echo "$(sed -n 's/^HELM_VERSION=//p' scripts/install-tools.sh)+gfake"
EOF
chmod +x "$dp/bin/kubectl" "$dp/bin/helm"; cp "$dp/bin/kubectl" "$dp/bin/helm" "$dp/home/bin/"
deploy_run() { # <flux-system Ready status>: runs the release's deploy.sh; output in $dp/out, calls in $dp/calls
  : >"$dp/calls"
  PATH="$dp/bin:$PATH" LAB_HOME="$dp/home" KUBECONFIG=/dev/null DEPLOY_CALLS="$dp/calls" DEPLOY_TOKEN="$dp/token" \
    FLUX_SYSTEM_READY="$1" NODE_ARGS='n1 ["server","--kube-proxy-arg","nodeport-addresses=127.0.0.1/32"]' \
    "$rel/deploy/deploy.sh" 0123456 >"$dp/out" 2>&1
}
smoked="$(printf 'smoke %s\n' "${dcomps[@]}" | sort)"
if ! deploy_run True; then fail "#141 AC6 deploy.sh with Flux applying everything succeeds" "$(tail -5 "$dp/out")"
elif grep -E '^(install |kubectl .*(apply|create|patch|replace|delete|edit|scale|rollout restart)|helm .*(install|upgrade|uninstall|rollback))' "$dp/calls"; then
  fail "#141 AC6 deploy.sh applies nothing: it did (calls above)"
elif [[ "$(grep '^smoke ' "$dp/calls" | sort)" != "$smoked" ]]; then
  fail "#141 AC6 deploy.sh still runs every smoke.sh" "$(grep '^smoke ' "$dp/calls" | xargs)"
elif [[ "$(grep -c 'rollout status deployment/.*-controller' "$dp/calls")" != 3 ]]; then
  fail "#141 AC6 deploy.sh waits for the three Flux controllers to roll out" "$(grep rollout "$dp/calls")"
else pass "#141 AC6 deploy.sh with every component Flux-managed applies nothing (no install.sh, kubectl apply, helm upgrade), waits for the Flux controllers, runs all ${#dcomps[@]} smokes"; fi
# Control: until Flux applies itself (flux-system not Ready, e.g. no deploy key yet), deploy.sh
# still bootstraps it with platform/flux/install.sh and nothing else.
if deploy_run False && [[ "$(grep '^install ' "$dp/calls")" == "install platform/flux" ]]; then
  pass "#141 AC6 control: flux-system not Ready -> deploy.sh installs platform/flux only"
else fail "#141 AC6 control: flux-system not Ready -> deploy.sh installs platform/flux only" "$(grep '^install ' "$dp/calls" | xargs) $(tail -3 "$dp/out")"; fi
# --- scripts/lib/crd_schemas.py (#129): pinned CRDs -> strict kubeconform schemas ---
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

# --- clients/opencode (#51 AC5): gateway URL, aliases, no client key, tunnel and 429 loop documented ---
oc=clients/opencode
python3 -c 'import json, sys
c = json.load(open(sys.argv[1])); p = c["provider"]["lab"]
assert p["options"]["baseURL"] == "http://localhost:8080/v1", p["options"]
assert "apiKey" not in p["options"] and sorted(p["models"]) == ["coder", "fast", "judge"], p
assert c["share"] == "disabled" and c["autoupdate"] is False, c' "$oc/opencode.json.example" &&
  ! grep -rq LAB_GATEWAY_KEY "$oc" && grep -qF 'ssh -N -L 8080:127.0.0.1:30080' "$oc/README.md" &&
  grep -qF 'seq 1 40' "$oc/README.md" && grep -qF '"model":"fast"' "$oc/README.md" &&
  pass "opencode example: localhost:8080/v1, coder/fast/judge, no key, no sharing/auto-update; README tunnel + 40x fast" ||
  fail "opencode example and README (#51 AC5)"
# one OpenCode pin (#83 AC2): clients/opencode/VERSION, quoted in the docs
ocv="$(cat "$oc/VERSION")"
[[ "$ocv" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && grep -qF "npm i -g opencode-ai@$ocv" docs/architecture.md &&
  grep -qE "^\| OpenCode \| $ocv " docs/architecture.md &&
  pass "OpenCode pin $ocv (clients/opencode/VERSION) matches docs/architecture.md" ||
  fail "OpenCode pin clients/opencode/VERSION ($ocv) differs from docs/architecture.md §9"
# --- clients/lab (#83): lab setup / tunnel / doctor against a fake HOME, stub opencode + ssh + HTTP ---
if labout="$(python3 -m unittest discover -s clients/lab -p 'test_*.py' 2>&1)"; then
  pass "clients/lab unit tests ($(grep -o 'Ran [0-9]* tests' <<<"$labout"))"
else fail "clients/lab unit tests" "$labout"; fi

# --- catalog/agents (#18): frontmatter valid for OpenCode 1.19.5, lab-tools only on the #115 allowlist, no writes ---
if agout="$(python3 -m unittest discover -s catalog/tests -p 'test_*.py' 2>&1)"; then
  pass "catalog agents ($(grep -o 'Ran [0-9]* tests' <<<"$agout"))"
else fail "catalog agents" "$agout"; fi

# --- data/fake-contoso (#112): Jira/Confluence fixtures schema, coverage, fake emails only ---
if fcout="$(python3 -m unittest discover -s data/fake-contoso -p 'test_*.py' 2>&1)"; then
  pass "fake-contoso fixtures ($(grep -o 'Ran [0-9]* tests' <<<"$fcout"))"
else fail "fake-contoso fixtures" "$fcout"; fi

# --- evals/jira-scout (#19): golden set cites real fixtures; runner scored against a stub opencode ---
if evout="$(python3 -m unittest discover -s evals/jira-scout -p 'test_*.py' 2>&1)"; then
  pass "jira-scout evals ($(grep -o 'Ran [0-9]* tests' <<<"$evout"))"
else fail "jira-scout evals" "$evout"; fi

# --- deploy/verify.sh (#142 AC8): fake kubectl, stub GitHub API + artifact, fake tree ---
if vout="$(scripts/tests/verify.sh 2>&1)"; then pass "verify agent ($(grep -c '^ok' <<<"$vout") checks)"
else fail "verify agent" "$(grep '^FAIL' <<<"$vout")"; fi
# #142 AC1: the timer runs every minute as labverify, the run is bounded, bootstrap installs both.
grep -qx 'OnCalendar=minutely' deploy/lab-verify.timer && grep -qx 'User=labverify' deploy/lab-verify.service &&
  grep -qx 'TimeoutStartSec=15min' deploy/lab-verify.service && grep -q 'lab-verify.timer' deploy/bootstrap-vm.sh &&
  grep -q 'flock -n' deploy/verify.sh &&
  pass "lab-verify.timer: minutely, as labverify, 15 min cap, lock, installed by bootstrap" ||
  fail "lab-verify.timer: minutely, as labverify, 15 min cap, lock, installed by bootstrap"

echo
((fails == 0)) && echo "self-tests: all passed" || echo "self-tests: $fails failed"
exit $((fails > 0))
