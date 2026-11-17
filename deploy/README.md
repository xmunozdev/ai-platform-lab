# deploy/

How the VM is set up and how it reports (ADRs 0010, 0021). Flux on the VM pulls `main`; the
verify agent posts `vm-smoke` to GitHub. Nothing in GitHub Actions can log in to the VM.

| File | Runs | What |
|---|---|---|
| `bootstrap-vm.sh` | once, as root, by the owner | k3s (pinned), firewall, ServiceAccounts + kubeconfigs, `labverify` user + `lab-verify.timer`; removes the old push path (`labdeploy`, its key, `lab-deployer`) if present |
| `firewall.sh` | from `bootstrap-vm.sh` | ufw: inbound only SSH + pod/service networks; retries, exits non-zero unless active with default deny |
| `k3s-config.sh` | from `bootstrap-vm.sh` | writes `/etc/rancher/k3s/config.yaml` (kube-proxy `nodeport-addresses=127.0.0.1/32`), prints `changed`/`unchanged` |
| `verify.sh` | every minute, as `labverify` (`lab-verify.timer` + `.service`) | installed root-owned as `/usr/local/lib/ai-platform-lab/verify`; Flux Ready at a new commit → commit status `vm-smoke`, `fix:` issue on red (#142; Flux health only, ADR 0022); keeps the verified tree in `/srv/ai-platform-lab` |

After a green `vm-smoke` on `main`, the `Edge check` workflow probes the VM from the internet
(ports, redirects, certificate). It holds only `DEPLOY_HOST` (and `DEPLOY_SSH_PORT`): addresses,
no credential.

## First-time setup (owner)

The VM has nothing from the repo yet, so copy `deploy/` from a laptop checkout:

```bash
scp -r deploy root@<VM_IP>:/root/lab-deploy
ssh root@<VM_IP> 'bash /root/lab-deploy/bootstrap-vm.sh'
```

Then create the GitHub environment `vm` with the secret the script prints (`DEPLOY_HOST`, and
`DEPLOY_SSH_PORT` if not 22), and add the verify token (below, #143).

**Flux on a new or rebuilt VM** (until #176): the bootstrap installs k3s but not Flux. Copy the
whole repo (`scp -r` of a checkout of `main`) to the VM and, as root, run once:

```bash
KUBECONFIG=/etc/rancher/k3s/k3s.yaml KUBE_CONTEXT=default LAB_ENV=vm bash <repo>/platform/flux/install.sh
```

It prints Flux's deploy key; add it read-only in GitHub → Settings → Deploy keys. From then on
Flux applies itself and every component from `main`.

Re-running the script is safe. Downloads retry for up to ~5 minutes and are checked against
checksums pinned in the script, so a flaky GitHub only slows it down. Upgrading k3s: bump
`K3S_VERSION`, `K3S_INSTALL_SHA256` and `K3S_BIN_SHA256` (from the release's
`sha256sum-amd64.txt`) here, the image in `scripts/e2e.sh` and `docs/architecture.md` §9, then
re-run.

## Re-running the bootstrap (k3s config or firewall changes, e.g. #52, #59)

No copying is needed. When `vm-smoke` goes green on a commit, the verify agent keeps Flux's tree
of it in `/srv/ai-platform-lab/releases/<sha>/` and points `/srv/ai-platform-lab/current` at it
(5 trees kept). So `current/deploy/` always holds the scripts of the last verified commit. As
root on the VM:

```bash
readlink /srv/ai-platform-lab/current     # releases/<sha>: main's last commit with a green vm-smoke
bash /srv/ai-platform-lab/current/deploy/bootstrap-vm.sh
```

Merge first and wait for `vm-smoke`, then re-run. If a commit can't go green until the bootstrap
has run, copy `deploy/` from the laptop as in the first setup. The copy in `/root/lab-deploy/`
from the first setup goes stale, so don't use it.

`k3s-config.sh` rewrites `/etc/rancher/k3s/config.yaml` only if its content differs. It keeps a
different old file as `config.yaml.bak.<timestamp>`. k3s restarts only when the file changed, and
the output says so ("k3s config … changed", "Restarting k3s"). Running pods keep running across a
k3s restart.

Afterwards, check the firewall:

```bash
ufw status verbose   # Status: active, Default: deny (incoming); 22/tcp, 10.42.0.0/16, 10.43.0.0/16
```

`firewall.sh` retries each ufw call and stops the bootstrap with "firewall NOT active" if ufw
doesn't end up active with default deny. Once (#59), ufw failed right after a k3s restart and the
firewall stayed off. If you see that message, run `ufw --force enable` and re-run the bootstrap.

## Debugging a red `vm-smoke`

The agent's issue `fix: VM smoke failed on <sha7>` holds the not-Ready Flux objects and, per
namespace, pods, warning events, describe + logs of unhealthy pods (as `lab-inspector`, never
Secrets). For more, the owner uses `kubectl` over the SSH tunnel.

## Verify agent (#142, ADR 0021)

`verify.sh` reports from the VM to GitHub whether Flux applied a commit: `vm-smoke` green = every
Kustomization and HelmRelease is Ready at it. It runs no smoke (smokes run on k3d, ADR 0022).
Nothing connects in, and CI holds no credential for it.

```mermaid
sequenceDiagram
  participant T as lab-verify.timer (every minute)
  participant V as verify.sh (labverify)
  participant K as k3s / Flux
  participant G as GitHub API
  T->>V: start (lock: one run at a time)
  V->>K: GitRepository lab revision (lab-smoke)
  alt same as the last verified commit
    V-->>T: exit, no API call
  else new commit
    V->>G: status vm-smoke pending
    V->>K: every Kustomization + HelmRelease Ready at it?
    alt not yet, < 15 min since first seen
      V-->>T: exit, look again next minute
    else not Ready after 15 min
      V->>G: failure + issue (Flux messages, inspect)
    else Ready
      V->>K: fetch Flux's artifact (sha256 = GitRepository status)
      V->>V: install pinned kubectl + gitleaks from it
      V->>G: success
      V->>V: current -> releases/<sha>, keep 5 trees
    end
  end
```

- **State**: `/var/lib/lab-verify/state` holds the last verified commit, the pending one and when
  it was first seen. Delete it to verify the current commit again. A second red on the same commit
  comments on the open issue `fix: VM smoke failed on <sha7>` instead of opening another. A commit
  is saved as verified only after its report is posted, so a failed GitHub call is retried next minute.
- **Identities**: `~labverify/.kube/smoke` (ServiceAccount `lab-smoke`: reads all but Secrets;
  `infra/k3s/README.md`) and
  `~labverify/.kube/inspector` (`lab-inspector`, for the issue's inspect output).
- **Token** (owner step, #143): a fine-grained PAT for this repository only, permissions
  **Commit statuses: read and write** and **Issues: read and write**, nothing else (the commit comes
  from source-controller, so no Contents access). Put it in `/etc/ai-platform-lab/verify-token`,
  owned `root:labverify`, mode `0640`; the bootstrap fixes owner and mode when the file exists.
  It reaches curl on stdin, never a command line or the journal. Rotate it yearly.
- **Secrets in reports**: the issue body goes through `gitleaks stdin` first; if anything is
  flagged (or gitleaks can't run) only the summary is posted, with a note.
- **Logs**: `journalctl -u lab-verify` (one line per status or issue posted).
  Status: `systemctl list-timers lab-verify.timer`.
- **Trust**: the pinned tool installer comes from `main` and runs as `labverify`, which can read the
  token file, so the token is as safe as `main`'s review rules. It can't push code.
  `labverify` also owns `/srv/ai-platform-lab`, from which root re-runs the bootstrap: code
  running as `labverify` could change what root runs next. That code is `main`'s, so this is
  the same trust again.
