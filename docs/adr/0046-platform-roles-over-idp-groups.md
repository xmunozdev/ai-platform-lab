# ADR 0046: Platform roles over IdP groups

**Status:** Accepted · 2026-12-19 (amends ADR 0027)

**Context:** business roles are Keycloak realm roles, checked in the gateway's rules, the models'
rules, the budget, hosted agents, workflows and contoso-hr: a new role means editing the realm and
several files. Roles should be created from the hub portal without touching the IdP.

**Decision:** Keycloak holds people and their groups; every contoso token carries `groups`.
`catalog/roles.yaml` defines each platform role: the groups whose members hold it and the tools,
hosted agents and workflows it grants. The gateway's rules are generated from it. The hub portal
edits it and opens one PR (ADR 0029). Systems of record decide data rules from their own data plus
`groups` (contoso-hr knows who reports to whom). Platform identities (`platform-admin`, `agent-*`,
`workflow-runner`) stay realm roles. Rejected: a realm role per business role (an IdP change each
time); roles in a database edited live (no review, one more store).

**Consequences:** a new role is live after its PR merges, with no realm change; joining a group is the
IdP admin's job. Group names are a contract between the IdP and the catalog: renaming one is a PR.

**Enterprise:** Entra security groups synced from AD/HR, mapped to app roles in the platform; APIM
policies on the groups claim.
