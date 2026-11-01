# ADR 0006: Free model tiers with fake data only

- **Status:** Accepted
- **Date:** 2026-11-01
- **Phase:** all

## Context
Requirement: €0 model cost. Free tiers (e.g., Gemini free tier) may use prompts and outputs to
improve products; some have regional terms.

## Decision
Use free tiers pooled behind agentgateway, with **fake data only** ("Contoso Iberia").
No company code, documents or credentials ever enter the lab.

## Consequences
- Quality and capacity vary; limits change without notice.
- Never add a payment method to any provider → nothing can bill us.

## Enterprise takeaway
Data classification drives model routing: sensitive data only to approved models with
processor agreements. Prototype this later as a gateway policy.
