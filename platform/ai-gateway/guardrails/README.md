# guardrails

Guard webhook behind `lab-gateway`: withholds tool results that carry a prompt injection (web pages,
Jira issues, documents; like Azure Prompt Shields) and masks personal email addresses in every model
request, prompts and tool results alike, keeping work addresses (`contoso.example`, `contoso-iberia.example`) so
Jira and HR answers still name people (a PII service like Azure AI Language PII behind APIM, ADR 0043).
`agentgateway` depends on it, not the other way round.

- `manifests/webhook.py`: stdlib Python in the pinned `python` image, from a ConfigMap, `guardrails.platform.svc:8080`.
  `POST /request` gets the conversation, answers Mask (same messages, changes in place) or Pass.
  Rules change by PR: `manifests/rules.yaml` (injection patterns), `ALLOWED_DOMAINS` (work domains).
- A role-`tool` result matching a rule becomes `[withheld: possible prompt injection]` and the run goes on;
  user messages are never withheld. Each one is a JSON line in the pod log (caller `sub`, tool, rule,
  `withheld`), never page text. The gateway adds `x-caller-sub` and `x-tool-names` (CEL on the model's webhook)
  because the webhook sees only role and text.
- Wired as `promptGuard.request.webhook` (`failureMode: FailClosed`) on each concrete model in
  `platform/ai-gateway/agentgateway/manifests/models.yaml`; the gateway patches masked text into the request
  in place, tool-call ids and roles untouched. Webhook down → model calls fail until it is back.
- Network: only the `lab-gateway` proxy connects; the webhook connects to nothing.

## Gotchas

- Webhook guards cannot be scoped: they see system prompt and every message; the response phase is unused.
- Paraphrased injections pass; model-based classifiers are out (ADR 0043). A false positive hides a result.
- The reply must keep the message count and roles, else the gateway rebuilds the request from it.
- A client resends its history on every call, so a withheld result is logged again on each later call of the run.
- Smoke for masking, withholding and fail-closed runs in `platform/ai-gateway/agentgateway/smoke.py` (needs the gateway and the LLM mock).

Docs: https://agentgateway.dev/docs/kubernetes/latest/llm/prompt-guards/
