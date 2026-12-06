# ADR 0028: Calibrated LLM judge

**Status:** Accepted · 2026-12-06

**Context:** golden sets pass on rule checks (sources cited, forbidden strings, "I don't know"),
so a wrong fact with the right citations passes. Free-tier quotas; the `judge` alias fails over.

**Decision:**
- The judge adds a verdict, it doesn't replace the rules: a case passes when both pass. Each
  case has a short `reference`; the judge grades content, rules grade citations.
- One call to `judge` at temperature 0, binary JSON verdict + reason. Rejected: 1–5 scores and
  best-of-3 (harder to label, triple the quota).
- Failover stays; every verdict records the provider model, and agreement with the owner's 30
  binary labels (target ≥ 85%) is reported per model. Rejected: abort on a fallback model.

**Consequences:** a judged run costs one extra call per passing case. A model the labels never
saw may grade differently: watch per-model agreement before trusting it in the CI gate.

**Enterprise:** LLM-as-judge evaluators calibrated against human labels (Azure AI Foundry
evaluations), as a release gate.
