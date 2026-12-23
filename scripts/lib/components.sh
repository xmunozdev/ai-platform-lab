# shellcheck shell=bash
# Component discovery and dependency resolution (see .claude/skills/k8s-component/SKILL.md).
# A component is a directory with an install.sh under infra/, platform/, tenants/ (flat or in a slice's
# folder, ADR 0049) or the e2e test fixtures.

LAB_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# All component paths, relative to the repo root.
list_components() {
  local roots=() r
  for r in infra platform tenants scripts/tests/fixtures; do [[ -d "$LAB_ROOT/$r" ]] && roots+=("$r"); done
  ((${#roots[@]})) || return 0 # find fails on a missing root, which kills callers under set -e
  (cd "$LAB_ROOT" && find "${roots[@]}" -name install.sh -not -path '*/e2e/*' -exec dirname {} \; | sort)
}

# Component folder names used more than once: "<name>: <path> <path> …" per line, nothing when all are
# unique. Flux names a component's Kustomization after its folder, so two would be one object.
duplicate_names() {
  list_components | awk -F/ '{n[$NF]++; at[$NF] = at[$NF] " " $0} END {for (k in n) if (n[k] > 1) print k ":" at[k]}' | sort
}

# Component READMEs over MAX_README lines, "<path>: <n> lines" each: agents read them every session.
MAX_README=40
long_readmes() {
  list_components | while read -r c; do
    [[ -f "$LAB_ROOT/$c/README.md" ]] || continue
    awk -v f="$c/README.md" -v max="$MAX_README" 'END {if (NR > max) print f ": " NR " lines"}' "$LAB_ROOT/$c/README.md"
  done
}

# Direct dependencies of one component (its deps file, comments and blanks ignored).
deps_of() {
  local f="$LAB_ROOT/$1/deps"
  [[ -f "$f" ]] && sed -e 's/#.*//' -e 's/[[:space:]]//g' "$f" | grep -v '^$' || true
}

# Components plus all their transitive deps, dependencies first. Fails on unknown or cyclic deps.
resolve_order() {
  local -A state=() # 1 = visiting, 2 = done
  local out=()
  visit() {
    local c="${1%/}"
    [[ -f "$LAB_ROOT/$c/install.sh" ]] || { echo "unknown component: $c" >&2; return 1; }
    [[ "${state[$c]:-}" == 2 ]] && return 0
    [[ "${state[$c]:-}" == 1 ]] && { echo "dependency cycle at: $c" >&2; return 1; }
    state[$c]=1
    local d
    for d in $(deps_of "$c"); do visit "$d" || return 1; done
    state[$c]=2
    out+=("$c")
  }
  local c
  for c in "$@"; do visit "$c" || return 1; done
  printf '%s\n' "${out[@]}"
}

# Components touched by the diff against <base> (smoked on PRs). Markdown files don't count.
# Changes to the e2e harness itself select the e2e test fixtures.
changed_direct() {
  local base="$1" files c
  files="$(cd "$LAB_ROOT" && git diff --name-only "$base"...HEAD; cd "$LAB_ROOT" && git ls-files --others --exclude-standard)"
  files="$(grep -v '\.md$' <<<"$files" || true)" # docs don't change what deploys
  for c in $(list_components); do
    if grep -q "^$c/" <<<"$files"; then echo "$c"
    elif [[ "$c" == scripts/tests/fixtures/* ]] && grep -qE '^scripts/(e2e\.sh|install-tools\.sh|lib/)' <<<"$files"; then echo "$c"; fi
  done
  return 0
}

# changed_direct plus every component that depends on them (installed on PRs, not smoked).
changed_components() {
  local all c d
  all="$(list_components)"
  local -A hit=()
  for c in $(changed_direct "$1"); do hit[$c]=1; done
  local grew=1
  while ((grew)); do # add reverse dependencies until nothing changes
    grew=0
    for c in $all; do
      [[ -n "${hit[$c]:-}" ]] && continue
      for d in $(deps_of "$c"); do
        if [[ -n "${hit[$d]:-}" ]]; then hit[$c]=1; grew=1; break; fi
      done
    done
  done
  for c in $all; do [[ -n "${hit[$c]:-}" ]] && echo "$c"; done
  return 0
}

# True when the diff against <base> only adds or changes the digest of our own images on the same
# tag (`image: ghcr.io/xmunozdev/<name>:<tag>[@sha256:…]`, the pin PR after an image push). e2e runs
# those images built from the tree (`:e2e`), so such a diff changes nothing it deploys.
pin_only() {
  [[ -z "$(cd "$LAB_ROOT" && git ls-files --others --exclude-standard)" ]] || return 1
  (cd "$LAB_ROOT" && git diff --no-renames -U0 "$1"...HEAD) | python3 -c '
import re, sys
pin = re.compile(r"^(\s*image: ghcr\.io/xmunozdev/[a-z0-9-]+:[A-Za-z0-9._-]+)(@sha256:[0-9a-f]{64})?\s*$")
lines = [l for l in sys.stdin.read().splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---"))]
old, new = [l[1:] for l in lines if l[0] == "-"], [l[1:] for l in lines if l[0] == "+"]
ok = bool(new) and len(old) == len(new)
for o, n in zip(old, new):
    mo, mn = pin.match(o), pin.match(n)
    ok = ok and bool(mo and mn and mo.group(1) == mn.group(1) and mn.group(2) and o != n)
sys.exit(0 if ok else 1)'
}

# What e2e smoke-tests: `smoke <c>` or `skip <c>` for every component in resolve_order.
# Mode `all` smokes everything; mode `targets` smokes only the given targets, not their deps.
smoke_plan() {
  local mode="$1" c t order
  shift
  local -A want=()
  for t in "$@"; do want[${t%/}]=1; done
  order="$(resolve_order "$@")" || return 1
  for c in $order; do
    if [[ "$mode" == all || -n "${want[$c]:-}" ]]; then echo "smoke $c"; else echo "skip $c"; fi
  done
}

# smoke_shard <i> <n> <components...>: the i-th of n parts, balanced by the lines of each smoke.py
# (its run time follows them): the longest first, each to the part with the fewest lines so far.
smoke_shard() {
  local i="$1" n="$2" c
  shift 2
  for c in "$@"; do echo "$(wc -l <"$LAB_ROOT/$c/smoke.py" 2>/dev/null || echo 0) $c"; done | sort -k1,1nr -k2 |
    awk -v i="$i" -v n="$n" '{m = 1; for (k = 2; k <= n; k++) if (sum[k] < sum[m]) m = k; sum[m] += $1 + 1; if (m == i) print $2}'
}

# True when Flux applies component <c> on the VM (ADR 0021): clusters/vm/components lists
# its Flux objects as `- ../../../<c>/flux` (check.sh requires it of every component).
flux_managed() {
  local f="$LAB_ROOT/clusters/vm/components/kustomization.yaml" c="${1%/}"
  [[ -f "$f" ]] && sed 's/#.*//' "$f" | grep -qE "^[[:space:]]*-[[:space:]]*\.\./\.\./\.\./${c//./\\.}/flux/?[[:space:]]*$"
}

# resolve_order, but when a Flux-managed component is in the set, platform/delivery/flux comes right
# after infra/k3s: Flux must exist before anything it applies, and infra/k3s must exist
# before Flux (namespace flux-system).
flux_order() {
  local c
  for c in $(resolve_order "$@"); do
    if flux_managed "$c" && [[ -f "$LAB_ROOT/platform/delivery/flux/install.sh" ]]; then
      resolve_order platform/delivery/flux "$@"; return
    fi
  done
  resolve_order "$@"
}

# install_all <logdir> <components...> (install order): runs each install.sh. infra/k3s and
# platform/delivery/flux at the head go one at a time; then each component starts once its deps in this
# run are installed, up to E2E_JOBS (default 4) at once. Each install's output is printed in one
# block when it ends; the first failure stops the others (and what they started).
# kill_tree <pid>: the process and everything it started.
kill_tree() {
  local p
  for p in $(pgrep -P "$1"); do kill_tree "$p"; done
  kill "$1" 2>/dev/null || true
}

install_all() {
  local logs="$1" c d f rc ready
  local -A run=() began=()
  shift
  declare -F log >/dev/null || log() { printf '%s\n' "$*"; }
  while (($#)) && [[ "$1" == infra/k3s || "$1" == platform/delivery/flux ]]; do
    log "install $1"
    "./$1/install.sh" || return 1
    shift
  done
  local todo=("$@") left
  while ((${#todo[@]} + ${#run[@]})); do
    left=()
    for c in "${todo[@]}"; do
      ready=1 # a dep still waiting or running holds it back; any other dep is installed
      for d in $(deps_of "$c"); do [[ " ${todo[*]} ${!run[*]} " == *" $d "* ]] && ready=0; done
      if ((ready && ${#run[@]} < ${E2E_JOBS:-4})); then
        log "install $c"
        f="$logs/install-${c//\//_}"; rm -f "$f.rc"
        { rc=0; "./$c/install.sh" >"$f.log" 2>&1 || rc=$?; echo "$rc" >"$f.rc"; } &
        run[$c]=$! began[$c]=$SECONDS
      else left+=("$c"); fi
    done
    todo=("${left[@]}")
    ((${#run[@]})) || { log "install: none of ${todo[*]} can start"; return 1; }
    # The first one to end (its exit code file appears); not `wait -n`, which loses a job that
    # ended while another was being reaped.
    c=""
    while [[ -z "$c" ]]; do
      for d in "${!run[@]}"; do [[ -s "$logs/install-${d//\//_}.rc" ]] && { c="$d"; break; }; done
      [[ -n "$c" ]] || sleep 1
    done
    f="$logs/install-${c//\//_}"
    wait "${run[$c]}" 2>/dev/null || true
    unset "run[$c]"
    rc="$(<"$f.rc")"
    cat "$f.log"
    if ((rc != 0)); then
      log "install $c failed (exit $rc)"
      for d in "${!run[@]}"; do
        kill_tree "${run[$d]}"; wait "${run[$d]}" 2>/dev/null || true
        log "install $d stopped"; cat "$logs/install-${d//\//_}.log"
      done
      return 1
    fi
    log "installed $c ($((SECONDS - began[$c]))s)"
  done
}
