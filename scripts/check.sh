#!/usr/bin/env bash
# Static checks: what CI runs before e2e (ADR 0009). Runs every step, then fails if any failed.
#   ShellCheck · tooling self-tests · per component: contract files, render, policy, kubeconform
#   · architecture doc lists components and chart versions · Mermaid diagrams render · gitleaks
# Env: CHECK_SKIP_MERMAID=1 skips the diagram render (needs Node + a Chrome for puppeteer).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck source=scripts/lib/components.sh
source scripts/lib/components.sh

failed=()
step() { echo; echo "== $1"; }
fail() { echo "FAIL: $1"; failed+=("$1"); }

step "shellcheck"
mapfile -t shells < <(git ls-files '*.sh'; git ls-files --others --exclude-standard '*.sh')
shellcheck -x "${shells[@]}" || fail "shellcheck"

step "tooling self-tests"
if scripts/tests/run.sh >/tmp/lab-selftests.log 2>&1; then tail -1 /tmp/lab-selftests.log
else cat /tmp/lab-selftests.log; fail "self-tests"; fi

# Schemas: Kubernetes built-ins, then the CRDs of our pinned charts (scripts/lib/crd_schemas.py),
# then the community catalog for CRDs we don't install ourselves. The catalog tracks `main`, so it
# can lag a pin: it rejected agentgateway v1.7.0's MCP guardrails.expression (#129).
crd_schemas="$(mktemp -d)"; trap 'rm -rf "$crd_schemas"' EXIT
step "CRD schemas from pinned charts"
scripts/render.sh platform/agentgateway-crds vm 2>/dev/null | python3 scripts/lib/crd_schemas.py "$crd_schemas" ||
  fail "CRD schemas from platform/agentgateway-crds"
kubeconform_args=(-strict -summary -ignore-missing-schemas
  -schema-location default
  -schema-location "$crd_schemas/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json')

for c in $(list_components); do
  step "component $c"
  for f in README.md install.sh smoke.sh; do [[ -f "$c/$f" ]] || fail "$c: missing $f"; done
  for f in install.sh smoke.sh; do [[ -f "$c/$f" && ! -x "$c/$f" ]] && fail "$c: $f not executable"; done
  ns=""
  [[ -f "$c/chart.env" ]] && ns="$(sed -n 's/^NAMESPACE=//p' "$c/chart.env")"
  [[ -z "$ns" && -f "$c/manifests/kustomization.yaml" ]] && ns="$(sed -n 's/^namespace:[[:space:]]*//p' "$c/manifests/kustomization.yaml")"
  envs=(vm); [[ -d "$c/e2e" || -f "$c/values-e2e.yaml" ]] && envs+=(e2e)
  for env in "${envs[@]}"; do
    if ! rendered="$(scripts/render.sh "$c" "$env" 2>&1)"; then echo "$rendered" | tail -20; fail "$c: render ($env)"; continue; fi
    python3 scripts/policy.py --env "$env" --default-namespace "$ns" --exemptions "$c/policy-exemptions" <<<"$rendered" ||
      fail "$c: policy ($env)"
    kubeconform "${kubeconform_args[@]}" <<<"$rendered" || fail "$c: kubeconform ($env)"
  done
done

step "architecture doc lists every component and chart version"
for c in $(list_components | grep -E '^(infra|platform)/'); do
  grep -qF "$(basename "$c")" docs/architecture.md || fail "docs/architecture.md does not mention component $c"
  if [[ -f "$c/chart.env" ]]; then
    v="$(sed -n 's/^CHART_VERSION=//p' "$c/chart.env")"
    grep -qF "$v" docs/architecture.md || fail "docs/architecture.md §9 lacks $c chart version $v"
  fi
done
echo "done"

step "Mermaid diagrams render"
if [[ "${CHECK_SKIP_MERMAID:-}" == 1 ]]; then
  echo "skipped (CHECK_SKIP_MERMAID=1); CI renders them"
else
  mm="${XDG_CACHE_HOME:-$HOME/.cache}/ai-platform-lab/mermaid-cli"
  [[ -x "$mm/node_modules/.bin/mmdc" ]] ||
    npm install --silent --no-audit --no-fund --prefix "$mm" @mermaid-js/mermaid-cli@11.4.2 >/dev/null 2>&1
  tmp="$(mktemp -d)"
  echo '{"args":["--no-sandbox"]}' >"$tmp/puppeteer.json"
  python3 - "$tmp" <<'EOF'
import pathlib, re, subprocess, sys
out = pathlib.Path(sys.argv[1])
files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
                       capture_output=True, text=True).stdout.split()
n = 0
for f in files:
    for i, block in enumerate(re.findall(r"```mermaid\n(.*?)```", pathlib.Path(f).read_text(), re.S), 1):
        n += 1
        (out / f"{f.replace('/', '__')}__{i}.mmd").write_text(block)
print(f"{n} diagram(s) found")
EOF
  for d in "$tmp"/*.mmd; do
    [[ -e "$d" ]] || continue
    "$mm/node_modules/.bin/mmdc" -q -p "$tmp/puppeteer.json" -i "$d" -o "${d%.mmd}.svg" >"$tmp/err" 2>&1 ||
      { head -5 "$tmp/err"; fail "Mermaid: $(basename "$d" .mmd | sed 's/__/\//g')"; }
  done
  rm -rf "$tmp"
fi

step "gitleaks"
gitleaks dir --redact --no-banner . || fail "gitleaks"

echo
if ((${#failed[@]})); then
  echo "check.sh: ${#failed[@]} failure(s):"; printf '  - %s\n' "${failed[@]}"; exit 1
fi
echo "check.sh: all green"
