#!/usr/bin/env python3
"""The agentgateway CRDs are served. What they enable is proven in platform/ai-gateway/agentgateway/smoke.py."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke

s = Smoke("platform/ai-gateway/agentgateway-crds")
rc, out = s.k("get", "crd", "agentgatewaymodels.agentgateway.dev", "-o", "name")
s.check("the API server serves agentgatewaymodels.agentgateway.dev", rc == 0, out)
s.flux_ready()
s.done()
