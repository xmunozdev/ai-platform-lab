# guardrails

Guard webhook behind `lab-gateway`: masks personal email addresses in every model request, prompts
and tool results alike, and keeps work addresses (`contoso.example`, `contoso-iberia.example`) so
Jira and HR answers still name people (a PII service like Azure AI Language PII behind APIM, ADR 0043).
`agentgateway` depends on it, not the other way round.

- `manifests/webhook.py`: stdlib Python in the pinned `python` image, from a ConfigMap, `guardrails.platform.svc:8080`.
  `POST /request` gets the conversation, answers Mask (same messages, `<EMAIL>` in place) or Pass; no
  text is logged. Rules change by PR; `ALLOWED_DOMAINS` is the work-domain list.
- Wired as `promptGuard.request.webhook` (`failureMode: FailClosed`) on each concrete model in
  `platform/agentgateway/manifests/models.yaml`; the gateway patches masked text into the request
  in place, tool-call ids and roles untouched. Webhook down → model calls fail until it is back.
- Network: only the `lab-gateway` proxy connects; the webhook connects to nothing.

## Gotchas

- Webhook guards cannot be scoped: they see system prompt and every message; the response phase is unused.
- The reply must keep the message count and roles, else the gateway rebuilds the request from it.
- Smoke for masking and fail-closed runs in `platform/agentgateway/smoke.py` (needs the gateway and the LLM mock).

Docs: https://agentgateway.dev/docs/kubernetes/latest/llm/prompt-guards/
