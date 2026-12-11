# oauth2-proxy (empty)

Nothing is deployed from here: `code.lab.xmunoz.dev` goes straight to Open WebUI, which signs
users in to realm `contoso` (ADR 0031; route in `platform/open-webui`). Its Flux Kustomization
stays with an empty path so Flux prunes the objects it applied on the VM; once `vm-smoke` is
green on that, this folder and its line in `clusters/vm/components` can go.

The hub portal runs its own oauth2-proxy container (`platform/hub-portal`).

Owner leftovers: Secret `agents/oauth2-proxy` (unused, may be deleted) and the lab-admin client
`opencode-web`.
