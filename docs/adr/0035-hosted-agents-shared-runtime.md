# ADR 0035: Hosted agents share one runtime, each with its own client

**Status:** Accepted · 2026-12-14 (builds on ADRs 0027, 0032; client authentication amended by ADR 0040)

**Context:** `contoso-assistant` was the only hosted agent, with its code, Deployment, gateway
model and Keycloak client written by hand. A second agent would copy all of it, and drift.

**Decision:** a hosted agent is an agent file, a prompt and an inventory entry with `hosted:
{model, maxToolCalls}`. `catalog/hosted.py` writes, per agent, a Deployment of the one runtime
(`platform/hosted-agents/manifests/agent.py`, named by `AGENT_NAME`), its Service, NetworkPolicies
and gateway model, its prompt and tools, and its confidential Keycloak client in `contoso.json`
(audience on `lab-gateway-exchange`, scope mapping, `${<AGENT>_CLIENT_SECRET}`). Each agent has
its own client and owner Secrets (`identity/keycloak-<agent>`, `agents/<agent>-client`), so a
leaked secret or a revoked client affects one agent. `check.sh` fails on a stale or hand-edited
generated file. Rejected: one shared client for every agent (one secret opens every agent's
exchange, and Keycloak can't tell them apart) and one multi-agent Deployment (one crash or
rollout takes them all down; a NetworkPolicy can't tell them apart).

**Consequences:** a new agent costs one pod (~32 Mi) and two owner Secrets; removing one leaves
its client in the realm and its secret in Keycloak's env (the reconcile Job never deletes clients)
until the owner deletes both. Every agent gets the same role scope; its tool list is enforced by
the runtime and the gateway's role rules. Runtime changes roll every agent.

**Enterprise:** Foundry Agent Service: agents as definitions on a shared runtime, each with its
own Entra agent identity.
