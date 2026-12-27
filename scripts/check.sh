#!/usr/bin/env bash
# Static checks: what CI runs before e2e (ADR 0009). Runs every step, then fails if any failed.
#   ShellCheck · Python compiles, lint and types · code rules · dashboard fields · tooling self-tests · unit tests · per component: contract files, render, policy, kubeconform
#   · clusters/vm (Flux root) · vendored Flux export unedited
#   · generated tables in docs/architecture.md · Mermaid diagrams render · gitleaks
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

step "Python compiles (smoke.py files, scripts/lib)"
mapfile -t pys < <(git ls-files '*.py'; git ls-files --others --exclude-standard '*.py')
if python3 -m py_compile "${pys[@]}"; then echo "${#pys[@]} files"; else fail "Python compile"; fi

step "Python lint (all) and types (platform/catalog)"
python3 scripts/lib/lint.py || fail "Python lint or types (scripts/lib/lint.py)"

step "code rules (no issue numbers; smoke.py proves outcomes, not config; skill sizes)"
python3 scripts/lib/code_rules.py || fail "code rules (scripts/lib/code_rules.py)"

step "a slice reads another only through contracts"
python3 scripts/lib/slice_rules.py || fail "slice rules (scripts/lib/slice_rules.py)"

step "dashboards query only what the gateway's access log and the collector send"
python3 scripts/lib/dashboard_fields.py || fail "dashboard fields (scripts/lib/dashboard_fields.py)"

step "tooling self-tests"
if scripts/tests/run.sh >/tmp/lab-selftests.log 2>&1; then tail -1 /tmp/lab-selftests.log
else cat /tmp/lab-selftests.log; fail "self-tests"; fi

step "unit tests (every test_*.py; an app's in a venv with its requirements.txt)"
python3 scripts/lib/unit_tests.py || fail "unit tests (scripts/lib/unit_tests.py)"

# Schemas: the CRDs of our pinned charts (scripts/lib/crd_schemas.py), then Kubernetes built-ins, then the
# community catalog for CRDs we don't install ourselves. The catalog tracks `main`, so it can lag a pin: it
# rejected agentgateway v1.7.0's MCP guardrails.expression. Downloads are kept in $schema_cache, since GitHub refuses
# a run that fetches each one per component; CI saves it when its cache key changes (ci.yml). "unexpected EOF" is a
# cut-off download: delete the folder. A "not found" is never kept, so ours come first, and CRDs themselves, which
# have no schema, are skipped.
crd_schemas="$(mktemp -d)"; trap 'rm -rf "$crd_schemas"' EXIT
inventory="$crd_schemas/inventory" # `component Kind namespace name` per vm object
renders="$crd_schemas/renders"; mkdir -p "$renders" # vm render per component, for doc_tables.py and flow_matrix.py
step "CRD schemas from pinned charts"
for c in platform/ai-gateway/agentgateway-crds platform/agent-runtime/kagent-crds platform/edge/cert-manager platform/delivery/flux; do
  scripts/render.sh "$c" vm 2>/dev/null | python3 scripts/lib/crd_schemas.py "$crd_schemas" || fail "CRD schemas from $c"
done
schema_cache="${XDG_CACHE_HOME:-$HOME/.cache}/ai-platform-lab/schemas"; mkdir -p "$schema_cache"
kubeconform_pinned=(-strict -summary -cache "$schema_cache" -skip CustomResourceDefinition
  -schema-location "$crd_schemas/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
  -schema-location default)
kubeconform_args=("${kubeconform_pinned[@]}" -ignore-missing-schemas
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json')

step "component folder names are unique (Flux names a Kustomization after the folder)"
dups="$(duplicate_names)"
if [[ -z "$dups" ]]; then echo "ok"; else echo "$dups"; fail "two components share a folder name"; fi

step "component READMEs within $MAX_README lines"
long="$(long_readmes)"
if [[ -z "$long" ]]; then echo "ok"; else
  echo "$long"; fail "component README over $MAX_README lines: merge or drop lines; detail goes in manifest comments, ADRs or a skill"
fi

for c in $(list_components); do
  step "component $c"
  for f in README.md install.sh smoke.py; do [[ -f "$c/$f" ]] || fail "$c: missing $f"; done
  for f in install.sh smoke.py; do [[ -f "$c/$f" && ! -x "$c/$f" ]] && fail "$c: $f not executable"; done
  ns=""
  [[ -f "$c/chart.env" ]] && ns="$(sed -n 's/^NAMESPACE=//p' "$c/chart.env")"
  [[ -z "$ns" && -f "$c/manifests/kustomization.yaml" ]] && ns="$(sed -n 's/^namespace:[[:space:]]*//p' "$c/manifests/kustomization.yaml")"
  envs=(vm); [[ -d "$c/e2e" || -f "$c/values-e2e.yaml" ]] && envs+=(e2e)
  for env in "${envs[@]}"; do
    if ! rendered="$(scripts/render.sh "$c" "$env" 2>&1)"; then echo "$rendered" | tail -20; fail "$c: render ($env)"; continue; fi
    inv=(); [[ "$env" == vm && "$c" != scripts/tests/fixtures/* ]] && inv=(--inventory "$inventory.one")
    python3 scripts/policy.py --env "$env" --default-namespace "$ns" --exemptions "$c/policy-exemptions" "${inv[@]}" <<<"$rendered" ||
      fail "$c: policy ($env)"
    [[ -f "$inventory.one" ]] && { sed "s|^|$c |" "$inventory.one" >>"$inventory"; rm -f "$inventory.one"; }
    [[ "$env" == vm && "$c" != scripts/tests/fixtures/* ]] && echo "$rendered" >"$renders/${c//\//__}.yaml"
    kubeconform "${kubeconform_args[@]}" <<<"$rendered" || fail "$c: kubeconform ($env)"
  done
done
# One owner per object: a component that redeclares another's ServiceAccount, default-deny or
# exempted role would take it over, since Flux applies both and the last apply wins (ADR 0023).
step "every object has one component"
dups="$(awk '{k = $2 " " $3 " " $4; if ((k in by) && by[k] != $1) print k ": " by[k] " and " $1; else by[k] = $1}' "$inventory" 2>/dev/null)"
if [[ -z "$dups" ]]; then echo "ok"; else echo "$dups"; fail "objects defined by two components"; fi

step "NetworkPolicies allow exactly the flows in docs/flows.yaml"
python3 scripts/lib/flow_matrix.py "$renders" docs/flows.yaml || fail "flow matrix (scripts/lib/flow_matrix.py; --print shows what is allowed)"

step "every Secret a manifest reads is one deploy/owner_secrets.py creates"
python3 scripts/lib/secret_refs.py "$renders" || fail "owner Secrets (scripts/lib/secret_refs.py)"

# The VM's Flux root: every object must have a schema (Flux CRs from the vendored CRDs),
# except the CRDs themselves (kubeconform has none for apiextensions; the export check below covers them).
step "clusters/vm (Flux root)"
if rendered="$(kubectl kustomize clusters/vm 2>&1)"; then
  python3 scripts/policy.py --env vm --exemptions platform/delivery/flux/policy-exemptions <<<"$rendered" ||
    fail "clusters/vm: policy"  # the root renders Flux itself
  kubeconform "${kubeconform_pinned[@]}" <<<"$rendered" || fail "clusters/vm: kubeconform"
else echo "$rendered" | tail -20; fail "clusters/vm: kustomize build"; fi
kubectl kustomize clusters/vm/components >/dev/null || fail "clusters/vm/components: kustomize build"

# Flux-managed components: dependsOn = deps, prune: disabled on Namespaces and CRDs,
# chart sources = chart pins, e2e overlays (scripts/lib/flux_check.py); their Flux objects
# against the Flux CRD schemas. Flux builds without load restrictions (release/ reads ../../).
step "Flux-managed components"
python3 scripts/lib/flux_check.py || fail "Flux rules (scripts/lib/flux_check.py)"
# Flux is the only delivery path on the VM (ADR 0021): an unlisted component would never be
# applied there. Every component goes through Flux.
for c in $(list_components); do
  [[ "$c" == platform/delivery/flux || "$c" == scripts/tests/fixtures/* ]] && continue
  grep -qxF "  - ../../../$c/flux" clusters/vm/components/kustomization.yaml ||
    fail "$c: not in clusters/vm/components (nothing would apply it on the VM)"
done
for c in $(list_components); do
  [[ -f "$c/flux/kustomization.yaml" ]] || continue
  for p in flux flux/e2e flux/release; do
    [[ -f "$c/$p/kustomization.yaml" ]] || continue
    if rendered="$(kubectl kustomize --load-restrictor LoadRestrictionsNone "$c/$p" 2>&1)"; then
      kubeconform "${kubeconform_pinned[@]}" <<<"$rendered" || fail "$c/$p: kubeconform"
    else echo "$rendered" | tail -5; fail "$c/$p: kustomize build"; fi
  done
done

# platform/delivery/flux/manifests/gotk-components.yaml is the untouched export of the pinned CLI;
# lab changes are kustomize patches. The CLI embeds the manifests, so this runs offline.
step "platform/delivery/flux export matches flux $(flux --version 2>/dev/null | awk '{print $3}')"
gotk=platform/delivery/flux/manifests/gotk-components.yaml
want_flux="$(sed -n 's/^# Flux Version: v//p' "$gotk")"
if [[ "$(flux --version 2>/dev/null)" != "flux version $want_flux" ]]; then
  fail "flux CLI is not $want_flux (scripts/install-tools.sh)"
elif ! diff -q <(flux install --export --components="$(sed -n 's/^# Components: //p' "$gotk")") "$gotk" >/dev/null; then
  fail "$gotk differs from 'flux install --export' (regenerate it, platform/delivery/flux/README.md)"
else echo "unchanged"; fi

# Versions and resources in docs/architecture.md come from the renders; a stale table fails CI,
# and a local run rewrites it.
step "generated tables in docs/architecture.md"
python3 scripts/lib/doc_tables.py "$renders" docs/architecture.md || fail "docs/architecture.md tables (re-run, commit)"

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
