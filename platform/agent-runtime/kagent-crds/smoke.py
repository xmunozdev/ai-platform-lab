#!/usr/bin/env python3
"""The kagent CRDs are served. What they enable is proven in platform/agent-runtime/kagent/smoke.py."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke

s = Smoke("platform/agent-runtime/kagent-crds")
rc, out = s.k("get", "crd", "agents.kagent.dev", "-o", "name")
s.check("the API server serves agents.kagent.dev", rc == 0, out)
s.flux_ready()
s.done()
