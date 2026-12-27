# deploy/: VM setup and verify agent

Flux on the VM pulls `main`; the verify agent posts `vm-smoke` to GitHub. Nothing in GitHub
Actions can log in to the VM (ADR 0021).

| File | Runs | What |
|---|---|---|
| `bootstrap-vm.sh` | once, as root | k3s (pinned), ufw, ServiceAccounts + kubeconfigs, `labverify` user + timer |
| `firewall.sh` | from bootstrap | ufw: inbound SSH + pod/service networks; fails unless active |
| `k3s-config.sh` | from bootstrap | kube-proxy `nodeport-addresses=127.0.0.1/32` (NodePorts on loopback only) |
| `owner_secrets.py` | once Flux is installed, as root | every Secret of a new install; run again for what was skipped |
| `verify.sh` | every minute as `labverify` | Flux Ready at a new commit → `vm-smoke` success; 15 min not Ready → failure + `fix:` issue |

## Start from scratch (a new VM, or this one wiped)

A wipe loses every chat, workflow run, booking, and Keycloak user or setting that isn't in Git. There are no copies.

1. **Wipe**, only to start over on the same VM, as root. The verify token and the last verified tree stay.

   ```bash
   /usr/local/bin/k3s-uninstall.sh
   ```

2. **Bootstrap**, as root on the VM, in a checkout of `main`. After a wipe: `cd /srv/ai-platform-lab/current`. On a new VM:

   ```bash
   apt-get update && apt-get install -y git && git clone https://github.com/xmunozdev/ai-platform-lab && cd ai-platform-lab
   ```

   Then, for both:

   ```bash
   bash deploy/bootstrap-vm.sh
   ```

3. **Flux**, in the same folder. It prints a deploy key; add it only when step 4 is running.

   ```bash
   KUBECONFIG=/etc/rancher/k3s/k3s.yaml KUBE_CONTEXT=default LAB_ENV=vm bash platform/delivery/flux/install.sh
   ```

4. **Secrets**, in the same folder. It waits for Flux, so now add the key in GitHub → Settings → Deploy keys, **read-only**,
   and delete the old one. Then it makes the passwords and asks for the outside tokens, saying where each comes from.
   Enter skips one and turns its feature off; run it again any time for the rest. Copy the hub portal GitHub App's `.pem`
   to the VM for its question, and delete it there afterwards.

   ```bash
   python3 deploy/owner_secrets.py
   ```

   Flux does the rest: follow it with `k3s kubectl get kustomizations -A`. `keycloak` still not Ready after 20 minutes
   (its Secrets came too late): delete Jobs `keycloak-master-frontend-url` and `keycloak-realm-contoso` in `identity`.
5. **Keycloak**, in its admin console (`platform/identity/keycloak/README.md`): add TOTP to `admin`, and create your user in
   realm `lab-admin`. `admin`'s password (the fake users' are in Secret `keycloak-contoso-users`):

   ```bash
   k3s kubectl -n identity get secret keycloak-admin -o jsonpath='{.data.password}' | base64 -d
   ```

**Outside the VM**, to change by hand:

- New IP: DNS (`lab.xmunoz.dev` and its names) and `DEPLOY_HOST` (+ `DEPLOY_SSH_PORT`) in GitHub environment `vm`, for the Edge check's probes.
- New VM: the verify token (below).
- New passwords: Jira's webhook uses the one in Secret `agents/workflow-jira-triage-hook`; GitHub Actions secrets
  `EVAL_EMPLOYEE_SECRET` and `EVAL_HR_SECRET` are those of Keycloak's clients `eval-ci-*`.
- Let's Encrypt gives the same names 5 certificates in 7 days: wipe more often and HTTPS waits.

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
