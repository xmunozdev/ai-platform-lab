# ADR 0012: Model gateway: Kubernetes mode, model aliases, gateway-only egress, loopback access

- **Status:** Accepted
- **Date:** 2026-11-08
- **Phase:** 2

## Context
Phase 2 puts agentgateway (v1.7.0, ADR 0002) in front of three free providers: Groq, Cerebras
and Gemini. Four things weren't settled: how aliases are modelled, how the gateway reaches
SaaS when NetworkPolicies can't match hostnames, how the laptop reaches the gateway now that
there is no API tunnel (#7), and whether clients authenticate before Phase 5.

## Options considered
1. Aliases: `AgentgatewayModel` virtual models (on by default in 1.7, a failover list per
   alias) vs one `AgentgatewayBackend` with priority groups and `modelAliases` (one chain shared by every alias).
2. Egress: 443 to public IPs for the gateway only vs `ipBlock` per provider (CDN ranges change)
   vs an egress proxy with a hostname allowlist (one more component).
3. Laptop access: NodePort bound to loopback via kube-proxy `nodeport-addresses` vs
   `kubectl port-forward` (new RBAC, fragile for streams). A plain NodePort is not an option:
   kube-proxy rewrites the traffic before ufw sees it.

## Decision
- Kubernetes mode in `platform`: Gateway API CRDs, controller, one Gateway `lab-gateway`.
- Each alias (`coder`, `fast`, `judge`) is a public virtual model, and concrete provider
  models are `Internal`, so clients can only use aliases.
- Only the gateway proxy gets egress: TCP 443 to `0.0.0.0/0` minus private, link-local and
  cluster ranges. Every other pod stays DNS-only.
- k3s runs with `nodeport-addresses=127.0.0.1/32`. The laptop uses `ssh -L` to
  `127.0.0.1:30080`.
- No client auth in Phase 2: the SSH tunnel and ingress policy are the boundary; JWT in Phase 5.

## Consequences
- `AgentgatewayModel` changed in 1.7, so upgrades need a docs read and an e2e run.
- A compromised gateway pod can reach any public HTTPS host. The data plane is the egress
  control point, and hostname filtering can be revisited with an egress proxy later.
- Every NodePort is loopback-only. Anything public later needs a deliberate ingress.

## Enterprise takeaway
Published aliases decouple clients from vendors. The gateway is the only path to models
(APIM with a private endpoint plus forced egress), and admin access is jump-host style.
