# ADR 0022: Lean verification

**Status:** Accepted · 2026-11-16 (amends ADRs 0009, 0021; e2e tiers updated 2026-12-22)

**Context:** tests and CI tooling were 44% of added lines, platform config 15%; a check per AC
and a blocking reviewer produced 20–30 checks per issue, a third restating Git or upstream.

**Decision:**
- A change ships with the checks that prove its outcome: happy path + a denial with a control
  per new security boundary; ≤ 5 new, usually 2–3.
- Smokes run on k3d only. Deployed = Flux Ready at the commit (`vm-smoke`). No auto-revert.
- Test tooling frozen unless the owner asks. Old checks that restate Git or upstream are deleted
  when they break, no sweeps.
- e2e tiers: the core one (happy paths and boundary denials, < 15 min) runs nightly on every
  component (`--all`), and on PRs that change an authorization path for the components they change;
  the full one (`--full`) runs weekly and on demand. Other PRs deploy without smoke.

**Consequences:** real providers, Atlassian and Let's Encrypt aren't checked after deploy;
behaviour bugs are found by using the lab or in Grafana.

**Enterprise:** behaviour and boundary tests before merge; health signals in production.
