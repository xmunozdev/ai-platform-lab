#!/usr/bin/env python3
"""guardrails webhook: only the lab-gateway proxy's label reaches it. What the gateway does with its
answers (masking, fail closed) is proved in platform/ai-gateway/agentgateway."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke

P = "platform"
s = Smoke("platform/ai-gateway/guardrails")
proxy = s.probe(P, "smoke-gr-proxy", {"gateway.networking.k8s.io/gateway-name": "lab-gateway"})
ctl = s.probe(P, "smoke-gr-ctl", {"smoke-role": "guardrails-egress-control"})  # e2e/: its egress allows the webhook
s.ready(proxy, ctl)
host = f"guardrails.{P}.svc"
s.denial("a pod without the proxy's label can't connect to the webhook", control=s.tcp(proxy, host, 8080),
         blocked=not s.tcp(ctl, host, 8080), control_why="the proxy-labelled pod can't connect either")
s.flux_ready()
s.done()
