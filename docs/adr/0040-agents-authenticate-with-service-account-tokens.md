# ADR 0040: Hosted agents authenticate to Keycloak with their service-account token

**Status:** Accepted · 2026-12-16 (amends ADR 0035)

**Context:** each hosted agent's Keycloak client had a client Secret the owner made in two places
(`identity/keycloak-<agent>`, `agents/<agent>-client`), so a new agent meant two Secrets by hand.

**Decision:** the client uses "Signed JWT - Federated" (Keycloak 26.8, enabled by default) with the realm's
identity provider `kubernetes` and subject `system:serviceaccount:agents:<agent>`. The pod mounts its own
service account's token, audience the realm's issuer, 10 minutes (the kubelet renews it), and sends it as
`client_assertion` on the token exchange and the brokering call. Keycloak reads the cluster's issuer
discovery with its own service account (the default `system:service-account-issuer-discovery` binding, and
egress to the API server). A pod with another service account's token is refused. Rejected: keeping
generated Secrets (a copy per agent, rotation by hand).

**Consequences:** a new agent needs no Secret. Accepted risk: Kubernetes tokens carry no reuse protection,
so anyone who reads one (a pod's mounted file) can use it until it expires; the short life and the pod's
NetworkPolicy are the limit. The reconcile Job fails, naming the flow, if the realm's client authentication
flow lacks the federated execution (a realm made before Keycloak 26.5). Other clients keep their Secrets.

**Enterprise:** Entra workload identity federation: a pod's projected token is exchanged for the app's
token, no client secret.
