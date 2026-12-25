#!/usr/bin/env python3
"""Writes the GitHub stand-in's view of main into the directory given: tree.json (Git trees API,
recursive) and blob-<sha>.json (Git blobs API) for the files the portal's forms read, from this
checkout. install.sh puts them in ConfigMap api-mock-repo."""
import base64, glob, hashlib, json, os, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..")
FILES = ("platform/catalog/*", "tenants/contoso/roles.yaml", "tenants/contoso/agents/*.*", "clients/opencode/opencode.json.example", "clients/opencode/agents/*",
         "tenants/contoso/agents/skills/*/*", "tenants/contoso/agents/*/manifests/agent.yaml",
         "tenants/contoso/tools/*.yaml", "platform/*/*/mcp-server.yaml", "tenants/contoso/*/*/mcp-server.yaml", "tenants/contoso/workflows/*", "platform/ai-gateway/mcp-gateway/manifests/*.yaml",
         "platform/experience/hub-portal/manifests/catalog.json",
         "platform/ai-gateway/agentgateway/manifests/agent-budget.yaml",
         "platform/ai-gateway/agentgateway/manifests/models.yaml",
         "platform/identity/keycloak/manifests/realms/contoso.json", "platform/identity/keycloak/manifests/realms/agents.json", "platform/agent-runtime/hosted-agents/manifests/*.*", "platform/agent-runtime/hosted-agents/manifests/*/*",
         "platform/experience/open-webui/manifests/models.json", "docs/architecture.md",
         "platform/experience/landing/sites.yaml", "platform/experience/landing/manifests/index.html",
         "platform/experience/hub-portal/app/static/favicon.svg", "tenants/contoso/systems/fake-contoso/hr/*.json")
out, tree = sys.argv[1], []
for path in sorted({p for g in FILES for p in glob.glob(g, root_dir=ROOT, recursive=True)}):
    full = os.path.join(ROOT, path)
    if not os.path.isfile(full) or "__pycache__" in path:
        continue
    data = open(full, "rb").read()
    sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    tree.append({"path": path, "mode": "100644", "type": "blob", "sha": sha, "size": len(data)})
    with open(os.path.join(out, f"blob-{sha}.json"), "w") as f:
        json.dump({"sha": sha, "encoding": "base64", "content": base64.b64encode(data).decode()}, f)
with open(os.path.join(out, "tree.json"), "w") as f:
    json.dump({"sha": "e2etree", "truncated": False, "tree": tree}, f)
