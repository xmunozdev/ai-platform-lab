#!/usr/bin/env bash
# PreToolUse guard: blocks commands that bypass the workflow (ADRs 0007-0009).
# Exit 2 = blocked; stderr is shown to Claude.
cmd="$(node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{try{process.stdout.write(JSON.parse(s).tool_input.command??"")}catch{}})')"

block() { echo "Blocked by .claude/hooks/guard-bash.sh: $1" >&2; exit 2; }

[[ "$cmd" =~ git[[:space:]]+push.*(--force|[[:space:]]-f([[:space:]]|$)) ]] && block "no force pushes; add a merge commit instead."
[[ "$cmd" =~ git[[:space:]]+push.*[[:space:]](origin[[:space:]]+)?(HEAD:)?main([[:space:]]|$) ]] && block "never push to main; open a PR from a claude/ branch."
[[ "$cmd" =~ --no-verify ]] && block "do not skip hooks; fix the failure."
[[ "$cmd" =~ (cat|less|head|tail|source|\.)[[:space:]]+[^|]*\.env([[:space:]]|$|\.) ]] && [[ ! "$cmd" =~ \.env\.example ]] && block "secrets in .env are off limits."

# Golden rule 1: Git is the only way into the real cluster. Mutating kubectl/helm commands and
# secret dumps are allowed only against a throwaway k3d cluster (context k3d-*).
verb() { # first non-flag word after the tool name; skips the values of -n/--namespace/--context/...
  local tool="$1" rest="${cmd#*"$1"}" skip=0 w
  for w in $rest; do
    if ((skip)); then skip=0; continue; fi
    case "$w" in
      -n | --namespace | --context | --kube-context | --kubeconfig | -f | -l | -o | -c) skip=1 ;;
      -*) ;;
      *) echo "$w"; return ;;
    esac
  done
}
risky=0
starts_kubectl="(^|[[:space:];|&(\"'])kubectl[[:space:]]"
starts_helm="(^|[[:space:];|&(\"'])helm[[:space:]]"
if [[ "$cmd" =~ $starts_kubectl ]]; then
  case "$(verb kubectl)" in
    apply | create | delete | replace | patch | edit | scale | set | label | annotate | drain | cordon | taint) risky=1 ;;
    rollout) [[ "$cmd" =~ rollout[[:space:]]+(restart|undo) ]] && risky=1 ;;
    get) [[ "$cmd" =~ get[[:space:]]+secrets?([[:space:]]|$).*-o ]] && risky=1 ;;
  esac
fi
if [[ "$cmd" =~ $starts_helm ]]; then
  case "$(verb helm)" in install | upgrade | uninstall | rollback) risky=1 ;; esac
fi
if ((risky)); then
  ctx=""
  [[ "$cmd" =~ --(kube-)?context[=[:space:]]+([^[:space:]]+) ]] && ctx="${BASH_REMATCH[2]}"
  [[ -z "$ctx" ]] && ctx="$(kubectl config current-context 2>/dev/null)"
  [[ "$ctx" == k3d-* ]] || block "kubectl/helm changes and secret reads only on a k3d test cluster (context '${ctx:-none}'). The VM changes only through merged PRs (ADR 0008)."
fi
exit 0
