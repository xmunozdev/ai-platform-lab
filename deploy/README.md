# deploy/: VM setup and verify agent

Flux on the VM pulls `main`; the verify agent posts `vm-smoke` to GitHub. Nothing in GitHub
Actions can log in to the VM (ADR 0021).

| File | Runs | What |
|---|---|---|
| `bootstrap-vm.sh` | once, as root | k3s (pinned), ufw, ServiceAccounts + kubeconfigs, `labverify` user + timer |
| `firewall.sh` | from bootstrap | ufw: inbound SSH + pod/service networks; fails unless active |
| `k3s-config.sh` | from bootstrap | kube-proxy `nodeport-addresses=127.0.0.1/32` (NodePorts on loopback only) |
| `verify.sh` | every minute as `labverify` | Flux Ready at a new commit → `vm-smoke` success; 15 min not Ready → failure + `fix:` issue; hourly: a backup (CronJob labelled `lab.ai/backup=true`, pods `app=<its name>`) without a success for 30 h → `fix:` issue |

## New VM

```bash
scp -r deploy root@<VM_IP>:/root/lab-deploy
```
```bash
ssh root@<VM_IP> 'bash /root/lab-deploy/bootstrap-vm.sh'
```

Then: GitHub environment `vm` with `DEPLOY_HOST` (+ `DEPLOY_SSH_PORT`), used only by the Edge
check probes. Verify token (below). Then bootstrap Flux once from a checkout of `main` on the VM:

```bash
KUBECONFIG=/etc/rancher/k3s/k3s.yaml KUBE_CONTEXT=default LAB_ENV=vm bash <repo>/platform/delivery/flux/install.sh
```

Add the printed key in GitHub → Settings → Deploy keys, **read-only**. Then create the owner
Secrets listed in each component README and ConfigMap `flux-system/lab-settings`.

## Re-run the bootstrap (k3s config, firewall, k3s upgrade)

The agent keeps the last verified tree at `/srv/ai-platform-lab/current`. Merge, wait for
`vm-smoke`, then as root:

```bash
bash /srv/ai-platform-lab/current/deploy/bootstrap-vm.sh
```
```bash
ufw status verbose   # active, deny incoming; 22/tcp, 10.42.0.0/16, 10.43.0.0/16
```

"firewall NOT active" → `ufw --force enable`, re-run. k3s upgrade: bump `K3S_VERSION` and both
SHA-256s here and the image in `scripts/e2e.sh`.

## Verify agent

- **Token** (owner): fine-grained PAT, this repo only, Commit statuses + Issues read/write.
  File `/etc/ai-platform-lab/verify-token`, `root:labverify`, `0640`. Rotate yearly.
- Red `vm-smoke` → issue `fix: VM smoke failed on <sha7>` with not-Ready Flux objects, events
  and logs (gitleaks-scanned, never Secrets).
- Logs: `journalctl -u lab-verify`. Re-verify: delete `/var/lib/lab-verify/state`.
- Identities: `lab-smoke` (read all but Secrets), `lab-inspector` (view) for reports.
- Trust: it runs tools from `main`, so the token is as safe as `main`'s review rules.
