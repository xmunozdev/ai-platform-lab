# deploy/

How merged changes reach the VM (ADRs 0008, 0010).

| File | Runs | What |
|---|---|---|
| `bootstrap-vm.sh` | once, as root, by the owner | k3s (pinned), firewall, ServiceAccounts + kubeconfigs, `labdeploy` user, deploy key |
| `ssh-entry.sh` | on every SSH call with the deploy key | installed root-owned as `/usr/local/lib/ai-platform-lab/ssh-entry`; allows only `deploy <sha>`, `inspect <ns>`, `status` |
| `deploy.sh` | on every deploy, as `labdeploy` | installs all components in dependency order, runs every `smoke.sh`, rolls back to the previous release on failure |

```mermaid
sequenceDiagram
  participant GA as Deploy workflow (GitHub)
  participant SE as ssh-entry (root-owned)
  participant D as deploy.sh (release)
  participant K as k3s
  GA->>SE: ssh labdeploy@VM "deploy <sha>" + git archive on stdin
  SE->>SE: unpack to releases/<sha>
  SE->>D: exec releases/<sha>/deploy/deploy.sh
  D->>K: install.sh per component (helm --atomic / apply)
  D->>K: smoke.sh per component
  alt all green
    D->>D: current -> releases/<sha>, keep 5 releases
  else failure
    D->>K: re-run previous release's deploy.sh
  end
  GA->>GA: check 6443/10250 closed from the internet
```

## First-time setup (owner)

```bash
scp -r deploy root@<VM_IP>:/root/lab-deploy
ssh root@<VM_IP> 'bash /root/lab-deploy/bootstrap-vm.sh'
```

Then create the GitHub environment `vm` with the secrets the script prints (`DEPLOY_HOST`,
`DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`, and `DEPLOY_SSH_PORT` if not 22) and run
Actions → Deploy. Until `DEPLOY_HOST` exists, Deploy skips with a notice.

Re-running the script is safe (keeps the key; `--rotate-key` makes a new one). Downloads retry
for up to ~5 minutes and are checked against checksums pinned in the script, so a flaky GitHub
only slows it down. Upgrading k3s: bump `K3S_VERSION`, `K3S_INSTALL_SHA256` and `K3S_BIN_SHA256`
(from the release's `sha256sum-amd64.txt`) here, the image in `scripts/e2e.sh` and
`docs/architecture.md` §9, then re-run.

## Debugging a failed deploy

Actions → Inspect → pick the namespace: pods, warning events, describe + logs of unhealthy pods,
resource usage. Read-only; never shows Secrets.
