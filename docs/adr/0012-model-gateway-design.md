# ADR 0012: Model gateway design

**Status:** Accepted · 2026-11-08 (laptop access amended by ADR 0033)

**Context:** agentgateway v1.7.0 over card-less free tiers (Groq, Gemini, OpenRouter `:free`).
NetworkPolicies can't match hostnames; plain NodePorts bypass ufw.

**Decision:**
- Kubernetes mode, one Gateway `lab-gateway` in `platform`.
- Aliases `coder`/`fast`/`judge` are public virtual models; provider models are `Internal`.
- Only the gateway proxy gets egress: :443 to public IPs. Others are DNS-only.
- Laptop: `nodeport-addresses=127.0.0.1/32` + SSH tunnel (not `port-forward`).

**Consequences:** a compromised proxy can reach any public HTTPS host (egress proxy later).
Every NodePort is loopback-only. Upgrades need a docs read + e2e (`AgentgatewayModel` changes).

**Enterprise:** published aliases; the gateway as the only path to models (APIM + forced
egress); jump-host admin access.
