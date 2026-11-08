# agentgateway

**Phase:** 2, 5, 6 · **Status:** controller + Gateway live (#10); models next (#50)

The single front door for model, MCP and A2A traffic, in Kubernetes mode: a **controller**
(control plane) watches Gateway API and agentgateway objects and pushes config over xDS to the
**proxy** (data plane) it deploys for each `Gateway`.

- #10 (this): controller and Gateway `lab-gateway` in `platform`, proxy ready for routes.
- Phase 2 next: model aliases `coder`, `fast`, `judge` (#50), failover and health policy (#11),
  loopback NodePort for the laptop (#51).
- Phase 5: JWT validation (Keycloak). Phase 6: MCP federation, CEL authz, token exchange.

**Enterprise mapping:** L1 AI gateway (`docs/architecture.md` §4), like Azure APIM AI Gateway:
the controller is the management plane, the proxy is the gateway unit. ADRs 0002, 0012.

## Install
Deps: `infra/k3s`, `platform/agentgateway-crds` (Gateway API + agentgateway CRDs).
`install.sh`:
1. Server-side apply `manifests/`: NetworkPolicies, `AgentgatewayParameters lab-gateway`,
   `Gateway lab-gateway` (it waits for the controller).
2. `helm upgrade --install agentgateway oci://cr.agentgateway.dev/charts/agentgateway --version
   v1.7.0 -f values.yaml --rollback-on-failure --wait`.
3. Waits for GatewayClass `agentgateway` Accepted, Gateway Programmed, proxy rolled out.

Key settings:
- `rbac.gatewayNamespaces: [platform]`: the controller writes only in `platform` (it still reads
  Secrets/ConfigMaps cluster-wide via the chart's ClusterRole; discovery is limited to the lab
  namespaces).
- Proxy: `AgentgatewayParameters` sets its resources, a **ClusterIP** Service (the default is
  LoadBalancer, and k3s ServiceLB would open host :80 ahead of ufw) and `enableIpv6: false` (k3s
  is IPv4-only; with IPv6 on, the proxy crashes where the kernel has none). `rawConfig` isn't
  validated: a wrong key crash-loops the proxy.
- Objects the controller creates in `platform`: Deployment/Service/ServiceAccount `lab-gateway`,
  Secrets `kgateway-xds-cert`, `lab-gateway-xds-ca`, `lab-gateway-session-key`.

**Network** (`manifests/network-policies.yaml`, on top of default-deny):

| From | To | Port |
|---|---|---|
| controller | API server (node IP: kube-router matches after DNAT, so 6443 to `0.0.0.0/0`, not 443) | 6443 |
| proxy (`gateway-class-name=agentgateway`) | controller (xDS, TLS + SA token) | 9978 |
| anyone | proxy | none yet (#51) |

## Verify
`smoke.sh` (#10 AC2–AC8): GatewayClass Accepted; Gateway Programmed **and** proxy Deployment
Available (Programmed alone was seen during a proxy crash loop); nothing in `agentgateway-system`;
controller can create Deployments in `platform`, not in `tools`; requests/limits on every
container, proxy's from `AgentgatewayParameters`, total ≤ 512Mi; images exactly `v1.7.0`;
settled probe pods prove the API-server and xDS paths and that other pods (in `platform` and
`tools`) are blocked, with the listener answering through the API-server service proxy as control;
a second `install.sh` changes no generation or pod UID (e2e only, so smoke stays read-only on
the VM). The `tools` → proxy check would pass on default-deny alone; the "other platform pods
reach neither" check is the one proving these policies are selective.

```bash
kubectl -n platform get gateway lab-gateway   # PROGRAMMED True
kubectl -n platform get pods                  # agentgateway-…, lab-gateway-… Running
```

## Resources
| Container | Requests | Limits | Idle (k3d) |
|---|---|---|---|
| controller | 50m / 64Mi | 500m / 192Mi | ~31Mi |
| proxy | 50m / 64Mi | 500m / 256Mi | ~9Mi |

448Mi of the 1536Mi `platform` quota; a proxy rollout briefly adds 256Mi. Re-size from
`kubectl top` on the VM once models carry traffic.

## Secrets
None yet. Provider API keys arrive with #9 / #50.

## Docs (pinned version)
agentgateway 1.7.x: https://agentgateway.dev/docs/kubernetes/latest/ (install/helm,
install/advanced, setup/gateway, setup/customize, reference/api-kubespec/parameters).
`AgentgatewayParameters` is `v1alpha1` with no kubeconform schema: e2e is the real check; read
the docs before every upgrade.
