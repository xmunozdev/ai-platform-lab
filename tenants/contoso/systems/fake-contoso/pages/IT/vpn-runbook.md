---
title: VPN access – IT Runbook
space: IT
updated: 2026-07-01
---

# VPN access – IT Runbook

Contoso Iberia uses an always-on VPN client on every company laptop since July 2026. It replaces the older GlobalProtect setup.

## Connect

- The client starts automatically at login and connects to vpn.contoso-iberia.example.
- Authentication uses your device certificate plus MFA. No separate VPN password is needed.
- Split tunnelling is enabled for Teams, so calls do not go through the VPN.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Certificate error | Renew the device certificate in the self-service portal |
| Drops every few minutes | Update the client to the latest version and reboot |
| Slow file downloads | Report it in the ITS project with label vpn |
| Hotel wifi blocks the VPN | Use your mobile hotspot, then open a ticket |

## Escalation

Outages that affect a whole office are handled by the network team. Open an Incident in the ITS project with labels vpn and outage.
