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
rm "$repo/platform/b/values.yaml"
[[ -z "$(changed_components "$base")" ]] && pass "no change, no components" || fail "no change, no components"

echo
((fails == 0)) && echo "self-tests: all passed" || echo "self-tests: $fails failed"
exit $((fails > 0))
