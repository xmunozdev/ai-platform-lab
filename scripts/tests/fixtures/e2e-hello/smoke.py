#!/usr/bin/env python3
"""The allowed client gets the page; any other pod is blocked by the NetworkPolicy."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "lib"))
from smoke import Smoke

s = Smoke("scripts/tests/fixtures/e2e-hello")
client = s.probe("tools", "smoke-client", {"role": "client"})
other = s.probe("tools", "smoke-other", {"role": "other"})
s.ready(client, other)
page = lambda p: "Welcome to nginx" in s.sh(p, "wget -qO- -T 5 http://hello:8080")[1]
allowed = s.check("the allowed client gets the page", page(client))
s.denial("other pods are blocked by the NetworkPolicy", control=allowed, blocked=not page(other))
s.done()
