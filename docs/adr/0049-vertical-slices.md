# ADR 0049: The repo is laid out in vertical slices

**Status:** Accepted · 2026-12-21

**Context:** every component sits flat in `platform/`, platform capabilities next to Contoso's workloads, and
`catalog/`, `evals/` and `data/` mix tenant content with platform code. Nothing shows who would own what.

**Decision:** a slice holds everything of one owner: `platform/<slice>/<component>/` for platform capabilities, by
namespace domain, and `tenants/<tenant>/` for what a tenant owns (one tenant is one slice).

| Target | From |
|---|---|
| `platform/edge/` | `platform/{public-gateway,cert-manager}` |
| `platform/identity/` | `platform/keycloak` |
| `platform/ai-gateway/` | `platform/{agentgateway,agentgateway-crds,guardrails}`, `platform/rovo-mcp` as `mcp-gateway` |
| `platform/agent-runtime/` | `platform/{kagent,kagent-crds,hosted-agents}` |
| `platform/experience/` | `platform/{open-webui,hub-portal,landing}` |
| `platform/observability/` | `platform/observability` (as `platform/observability/observability`) |
| `platform/delivery/` | `platform/flux` |
| `platform/tools/` | `platform/web-search` |
| `platform/catalog/` | `catalog/*.py`, `schema.yaml`, `README.md`, `tests/` (generators, not a component) |
| `tenants/contoso/systems/` | `platform/contoso-hr`, `data/fake-contoso` |
| `tenants/contoso/tools/` | `platform/penpot-mcp`, `catalog/mcp/*.yaml` (an in-cluster server's entry then moves next to its component) |
| `tenants/contoso/agents/` | `platform/jira-digest`, `catalog/agents/*.md`, `catalog/{prompts,skills}/`, `catalog/inventory.yaml` |
| `tenants/contoso/workflows/`, `roles.yaml`, `evals/` | `catalog/workflows/`, `catalog/roles.yaml`, `evals/` |
| unchanged | `infra/k3s`, `clusters/vm`, `deploy/`, `clients/`, `scripts/`, `docs/`, `.github/`, `.claude/` |
| removed | `platform/agentregistry` (a placeholder README; ADR 0027 has the decision) |

Rules:
- A slice reads another only through contracts: generated catalog output, `deps`, labels, Flux wiring.
  `platform/catalog/` alone reads a tenant's catalog sources and writes the generated files into other slices.
- A component's folder name is unique in the repo: Flux names its Kustomization after it, and a move never
  renames one. `rovo-mcp` is renamed before its move: a new name is a new Kustomization, which must adopt the old objects.
- The guarded paths (`scripts/lib/guarded.sh`) follow a file in the PR that moves it.
- A repo split waits for a second owner. Rejected: splitting now (one owner, two PRs per change); slices by
  technology (charts, manifests, apps), which every change would cross.

**Consequences:** the moves are path-only PRs, one group of slices each, with a vm render unchanged except for paths. Paths get
longer, and the tooling must find components at both depths and under `tenants/`. ADRs keep the paths of their date.

**Enterprise:** a platform-team repo plus one repo per tenant, as in Flux multi-tenancy; `tenants/contoso/` is the
folder that would become the tenant's repo.
