#!/usr/bin/env python3
"""cert-manager's webhook admits a valid Certificate and denies an invalid one, and only
cert-manager's pods reach the API server. Issuance is proven by platform/edge/public-gateway."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "lib"))
from smoke import Smoke

N = "cert-manager"
s = Smoke("platform/edge/cert-manager")
cert = lambda extra: ("apiVersion: cert-manager.io/v1\nkind: Certificate\n"
                      f"metadata: {{name: smoke, namespace: {N}}}\n"
                      f"spec: {{secretName: smoke, dnsNames: [smoke.example], issuerRef: {{name: x, kind: Issuer}}{extra}}}\n")
rc, good = s.k("apply", "--dry-run=server", "-f", "-", input=cert(""))
rc2, bad = s.k("apply", "--dry-run=server", "-f", "-", input=cert(", duration: 1m"))
s.denial("the webhook denies an invalid Certificate", control=rc == 0, blocked="webhook.cert-manager.io" in bad and "denied" in bad,
         why=bad[-200:], control_why="a valid Certificate wasn't admitted: " + good[-200:])

cm = s.probe(N, "smoke-cm", {"app.kubernetes.io/instance": "cert-manager"})
none = s.probe(N, "smoke-none", {"role": "other"})
s.ready(cm, none)
# The `kubernetes` Service: kube-router matches the node's port 6443 after DNAT.
s.denial(f"an unlabelled pod in {N} can't reach the API server", control=s.tcp(cm, "kubernetes.default.svc", 443),
         blocked=not s.tcp(none, "kubernetes.default.svc", 443), control_why="a pod labelled like cert-manager can't either")
s.flux_ready()
s.done()
