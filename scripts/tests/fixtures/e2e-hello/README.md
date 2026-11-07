# e2e-hello (test fixture)

Not deployed to the VM. A minimal component that follows the contract in
`.claude/skills/k8s-component/SKILL.md`, used to test `scripts/e2e.sh` itself: an
unprivileged nginx in `tools`, default-deny plus one NetworkPolicy that only lets pods
labelled `role=client` in. CI runs it whenever the e2e harness changes.
