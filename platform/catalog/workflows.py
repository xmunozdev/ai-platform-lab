#!/usr/bin/env python3
"""Workflows from the catalog (ADR 0042): `tenants/contoso/workflows/<name>.yaml` is a trigger and steps that
the runner (platform/agent-runtime/hosted-agents/manifests/workflows/workflow.py) executes as the signed-in user.
Every workflow is a model `workflow-<name>` on lab-gateway; the one runner Deployment `workflows`
(namespace agents) serves them all, with its own Keycloak client `workflows` (federated, like a hosted
agent's). Writes:
  platform/agent-runtime/hosted-agents/manifests/workflows/workflows.yaml  Deployment, Service, NetworkPolicies, gateway models
  platform/agent-runtime/hosted-agents/manifests/workflows/catalog.json    the workflows, as the runner reads them
  (the runner's client and its role scope: platform/identity/keycloak/manifests/realms/contoso.json, by hosted.py)

    python3 platform/catalog/hosted.py          # rewrites everything generated from the catalog, these too
    python3 platform/catalog/workflows.py       # checks the workflow files

A workflow file: description, trigger (`chat`, or
`{schedule: "<cron>"}`: five fields, UTC, runs on the timer as the runner's own client, with no caller (tenants/contoso/roles.yaml grants it to nobody) and
never offered as a chat model; its steps are tool steps like those after an approval; or `{webhook: jira}`: a signed
POST to api.lab/hooks/<name> starts it the same way, with {{issue}} the new issue's key), maxSteps (1-20: the run stops after that many steps) and steps, each with an `id` and one of
  tool: <MCP tool> [args: {name: text}]   call a catalog tool as the user (what /mcp lets them call)
  agent: <hosted agent> ask: <text>       ask a hosted agent one question as the user
  if: {step: <id>, contains: <text>}, then: [steps], else: [steps]   run one branch, by an earlier step's result
  approval: {role: <group>, text: <text>}   park the run until another person with that role approves
Texts may carry {{<id>}}, the result of an earlier step, or {{requester}}, {{input}} (the user's message), {{start}} and
{{end}} (its first two dates, YYYY-MM-DD) and, after an approval, {{approver}}. The steps after an approval run as the
approver (ADR 0045), so their tools' roles must include the approval's role; a tool marked `afterApproval` (a write)
runs only there. A scheduled workflow runs as the runner's client `workflows` (ADR 0045): realm role RUNNER_ROLE, the
same for every timer and webhook, so its tools' roles must include it; adding one changes no realm file.
"""
import json
import pathlib
import re
import sys
from collections.abc import Iterator
from typing import Any, NoReturn

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent  # in the portal image: /, never read
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mcp  # noqa: E402
from mcp import Entry  # noqa: E402

DIR = "tenants/contoso/workflows"
OUT = "platform/agent-runtime/hosted-agents/manifests/workflows"
RUNNER = "workflows"  # the runner's Deployment, service account and Keycloak client
STATE = "/var/lib/workflows"  # the runner's claim: parked runs
PREFIX = "workflow-"  # the gateway model of workflow <name> is workflow-<name>
APPROVALS = "approvals"  # workflow-approvals is the runner's own chat model, where people decide on waiting runs
KEYS = {"description", "trigger", "maxSteps", "steps"}
TRIGGERS = ["chat", "schedule"]
HOOK_SOURCES = ["jira"]  # `{webhook: <source>}`: who signs the POSTs (Jira Cloud: X-Hub-Signature, HMAC-SHA256 of the body)
HOOK_PORT = 8082  # the runner's port for /hooks/<name>, and nothing else
HOOK_DIR = "/var/run/hooks"  # each webhook workflow's Secret is mounted at HOOK_DIR/<name>/secret
CRON_FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))  # minute hour day-of-month month day-of-week (0 and 7: Sunday)
CRON_PART = re.compile(r"^(\*|\d+(-\d+)?)(/[1-9]\d*)?$")
NAME = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
ID = re.compile(r"^[a-z][a-z0-9_]*$")
REF = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
STEP_KEYS = {"tool": {"id", "tool", "args"}, "agent": {"id", "agent", "ask"}, "if": {"id", "if", "then", "else"},
             "approval": {"id", "approval"}}
MARKER = "(approval)"  # in `seen` once an approval step has been passed
HOOK = "(webhook)"  # in `seen` from the start of a webhook workflow
BUILTINS = ["requester", "input", "start", "end"]  # {{name}} in any text
HOOK_BUILTINS = ["requester", "issue"]  # {{name}} in a webhook workflow's texts: the new issue's key


RUNNER_ROLE = mcp.WORKFLOW_ROLE  # the realm role of the runner client's own token: what every timer runs as


def scheduled(w: Entry) -> bool:
    """True for a workflow that runs as the runner's own client (a timer or a webhook), not as a user."""
    return isinstance(w["trigger"], dict)


def webhook(w: Entry) -> str:
    """The source of a webhook workflow's POSTs, else ''."""
    return w["trigger"].get("webhook", "") if scheduled(w) else ""


def secret_name(name: str) -> str:
    """The Secret holding webhook workflow `name`'s signing key (key `secret`), made by the owner."""
    return f"workflow-{name}-hook"


def chat(loaded: dict[str, Entry]) -> dict[str, Entry]:
    """The workflows a user starts from chat (each a gateway model)."""
    return {n: w for n, w in loaded.items() if not scheduled(w)}


def cron_ok(text: Any) -> bool:
    """True for five cron fields of `*`, numbers, ranges, lists and steps within their bounds."""
    fields = text.split() if isinstance(text, str) else []
    if len(fields) != 5:
        return False
    for field, (lo, hi) in zip(fields, CRON_FIELDS, strict=True):
        for part in field.split(","):
            if not CRON_PART.match(part):
                return False
            nums = [int(n) for n in re.findall(r"\d+", part.split("/")[0])]
            if any(not lo <= n <= hi for n in nums) or nums != sorted(nums):
                return False
    return True


def fail(file: str, msg: str) -> NoReturn:
    raise mcp.CatalogError(f"{DIR}/{file}: {msg}")


def load(root: pathlib.Path = ROOT) -> dict[str, Entry]:
    """{name: workflow} of tenants/contoso/workflows/*.yaml, validated against the MCP catalog, the hosted
    agents and the realm's groups."""
    # hosted is imported late: it imports this module for the runner's client and files.
    import hosted
    servers = mcp.load_all(root)
    tools = {t["name"]: t for t in mcp.tools(servers)}
    agents = {n for n, h in hosted.agents(root).items() if not h.get("router")}  # a step names the agent itself
    realm_groups = hosted.realm_groups(root)
    platform = mcp.load_roles(root)
    out = {}
    for path in sorted((root / DIR).glob("*.yaml")):
        file, name = path.name, path.stem
        w = mcp.read_yaml(path.read_text())
        if not NAME.match(name) or len(name) > 40:
            fail(file, "the name must be lowercase words joined by '-', ≤ 40 chars")
        if name == APPROVALS:
            fail(file, "the name is taken: workflow-approvals is where people decide on waiting runs")
        timer = isinstance(w, dict) and isinstance(w.get("trigger"), dict)
        if not isinstance(w, dict) or set(w) != KEYS:
            fail(file, f"needs exactly {', '.join(sorted(KEYS))} (who may run it is tenants/contoso/roles.yaml)")
        if not isinstance(w["description"], str) or not w["description"].strip():
            fail(file, "description must be a sentence")
        if timer:
            tr = w["trigger"]
            if tr.get("webhook") is not None and set(tr) == {"webhook"}:
                if tr["webhook"] not in HOOK_SOURCES:
                    fail(file, f"trigger webhook must be one of {', '.join(HOOK_SOURCES)}")
            elif set(tr) != {"schedule"} or not cron_ok(tr["schedule"]):
                fail(file, "trigger must be chat, {schedule: \"<five cron fields>\"} (e.g. \"0 2 * * *\", UTC) or {webhook: jira}")
        elif w["trigger"] not in TRIGGERS[:1]:
            fail(file, f"unknown trigger {w['trigger']!r} (chat, {{schedule: <cron>}} or {{webhook: jira}})")
        by, groups = mcp.granted(platform, name)
        if timer and groups:
            fail(file, f"a scheduled workflow runs as the runner's client: {', '.join(by)} can't grant it")
        if not timer and not groups:
            fail(file, f"no role in {mcp.ROLES} grants it (a role lists it in `workflows`)")
        if type(w["maxSteps"]) is not int or not 1 <= w["maxSteps"] <= 20:
            fail(file, "maxSteps must be 1-20")
        check_steps(file, w["steps"], start(w), tools, agents, realm_groups, RUNNER_ROLE, top=True)
        out[name] = {**w, "groups": groups}
    for t in (t for t in tools.values() if "starts" in t):
        w = chat(out).get(t["starts"])
        if not w or "approval" not in w["steps"][0] or {p["name"] for p in t["params"]} - {"input", "start", "end"}:
            raise mcp.CatalogError(f"tool {t['name']}: starts must name a chat workflow whose first step is an approval, and its params are input, start or end")
        if "tool" in w:
            raise mcp.CatalogError(f"tool {t['name']}: workflow {t['starts']} has a tool that starts it already")
        needs = {x for x in ("start", "end") if "{{" + x + "}}" in json.dumps(w["steps"])}
        if needs - {p["name"] for p in t["params"] if not p.get("optional")}:
            raise mcp.CatalogError(f"tool {t['name']}: workflow {t['starts']} uses {', '.join(sorted(needs))}: each is a param, not optional")
        w["tool"] = {k: t[k] for k in ("name", "about", "params")}
    stray = sorted({x for r in platform.values() for x in r["workflows"]} - set(out))
    if stray:
        fail("roles.yaml", f"workflows: {', '.join(stray)} is no workflow file")
    return out


def start(w: Entry) -> list[str]:
    """`seen` before the first step: a timer's or webhook's steps all run as the workflow."""
    return ([MARKER] + ([HOOK] if webhook(w) else [])) if scheduled(w) else []


def step_errors(w: Entry, tools: dict[str, Entry], agents: set[str], groups: set[str]) -> list[str]:
    """What load() would refuse about each step of the workflow `w`, '' for a good one, in reading order (a condition, its
    then branch, its else branch): for an editor."""
    found: list[str] = []
    check_steps("", w["steps"], start(w), tools, agents, groups, RUNNER_ROLE, top=True, found=found)
    return found


def check_steps(file: str, steps: Any, seen: list[str], tools: dict[str, Entry], agents: set[str], groups: set[str], me: str,
                top: bool = False, found: list[str] | None = None) -> None:
    """`seen`: the ids so far, plus MARKER once a step parks the run, or from the start on a timer. From then on the
    steps run as `me`: the runner's role on a timer, or the approval's role (the approver). With `found`, an error doesn't
    stop the check: each step adds its message there."""
    if not isinstance(steps, list) or not steps:
        fail(file, "steps must be a non-empty list")
    for st in steps:
        try:
            check_step(file, st, seen, tools, agents, groups, me, top)
            error = ""
        except mcp.CatalogError as e:
            if found is None:
                raise
            error = re.sub(r"^.*?: (step [^:]*: )?", "", str(e), count=1)
        if found is not None:
            found.append(error)
        seen.append(st["id"])
        if "approval" in st:
            seen.append(MARKER)  # the marker: the steps from here on run as the approver
            me = st["approval"]["role"]
        for branch in ("then", "else"):
            if "if" in st and (st.get(branch) or found is None and branch in st):
                check_steps(file, st[branch], seen, tools, agents, groups, me, found=found)


def check_step(file: str, st: Any, seen: list[str], tools: dict[str, Entry], agents: set[str], groups: set[str], me: str, top: bool) -> None:
    """One step's own fields, not its branches."""
    after = MARKER in seen
    timer = seen[:1] == [MARKER]  # a timer has no user message, dates or approver
    kinds = [k for k in STEP_KEYS if isinstance(st, dict) and k in st]
    if len(kinds) != 1:
        fail(file, f"step {st!r}: a step is one of tool, agent or if")
    kind = kinds[0]
    if set(st) - STEP_KEYS[kind] or not ID.match(str(st.get("id", ""))) or st["id"] in seen:
        fail(file, f"step {st.get('id')!r}: needs a unique id (lowercase words joined by '_'), and only "
                   f"{', '.join(sorted(STEP_KEYS[kind]))}")
    texts = []
    if kind == "tool":
        if st["tool"] not in tools:
            fail(file, f"step {st['id']}: unknown tool {st['tool']!r}: not in the MCP catalog")
        if st["tool"] in mcp.DECISIONS:
            fail(file, f"step {st['id']}: {st['tool']} decides a run: only a person calls it")
        if "starts" in tools[st["tool"]]:
            fail(file, f"step {st['id']}: {st['tool']} starts a workflow itself: only an agent or a person calls it")
        t = tools[st["tool"]]
        if t.get("agentOnly"):
            fail(file, f"step {st['id']}: only hosted agents may call {st['tool']}"
                       + ("" if timer else f": use an agent step that asks {' or '.join(t['agents'])}"))
        if not after and mcp.workflow_only(t):
            fail(file, f"step {st['id']}: {st['tool']} is called as the user, so it can't be a tool only a workflow calls"
                       + (" (afterApproval: after an approval step)" if mcp.after_approval(t) else ""))
        if after and me not in t["roles"]:
            fail(file, f"step {st['id']}: {st['tool']} is called "
                       + (f"by the runner on a timer or webhook: its roles must name {me} (granting it is a catalog change)" if timer else
                          f"as the approver (role {me}): its roles must include {me}"))
        if timer and mcp.after_approval(t):
            fail(file, f"step {st['id']}: {st['tool']} runs only after an approval (afterApproval)")
        args = st.get("args", {})
        if not isinstance(args, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in args.items()):
            fail(file, f"step {st['id']}: args must map names to text")
        if "params" in t:
            takes = {p["name"]: "optional" in p for p in t["params"]}
            if unknown := sorted(set(args) - set(takes)):
                fail(file, f"step {st['id']}: {st['tool']} takes no {', '.join(unknown)}: it takes {', '.join(takes) or 'nothing'}")
            if missing := [n for n, optional in takes.items() if not optional and not args.get(n, "").strip()]:
                fail(file, f"step {st['id']}: {st['tool']} needs {', '.join(missing)}")
        texts = list(args.values())
    elif kind == "agent":
        if timer:
            fail(file, f"step {st['id']}: an agent acts as a user; on a timer only tools run")
        if st["agent"] not in agents:
            fail(file, f"step {st['id']}: unknown agent {st['agent']!r} (a hosted agent in tenants/contoso/agents)")
        if not isinstance(st.get("ask"), str) or not st["ask"].strip():
            fail(file, f"step {st['id']}: ask must be text")
        texts = [st["ask"]]
    elif kind == "approval":
        ap = st["approval"]
        if seen[:1] == [MARKER]:
            fail(file, f"step {st['id']}: a scheduled workflow has no approval step (nobody is there to decide)")
        if not top or after:
            fail(file, f"step {st['id']}: one approval, not inside an if")
        if not isinstance(ap, dict) or set(ap) != {"role", "text"} or ap["role"] not in groups \
                or not isinstance(ap["text"], str) or not ap["text"].strip():
            fail(file, f"step {st['id']}: approval needs {{role: <group>, text: <text>}}")
        texts = [ap["text"]]
    else:
        cond = st["if"]
        if not top:
            fail(file, f"step {st['id']}: an if inside an if")
        if not isinstance(cond, dict) or set(cond) != {"step", "contains"} or cond["step"] not in seen \
                or not isinstance(cond["contains"], str) or not cond["contains"].strip():
            fail(file, f"step {st['id']}: if needs {{step: <earlier id>, contains: <text>}}")
        if not (isinstance(st.get("then"), list) and st["then"]):
            fail(file, f"step {st['id']}: if needs a then branch")
    hook = HOOK in seen
    known = set(seen) | (set(HOOK_BUILTINS if hook else BUILTINS[:1]) if timer else set(BUILTINS) | ({"approver"} if after else set()))
    for ref in (m for t in texts for m in REF.findall(t)):
        if ref not in known:
            fail(file, f"step {st['id']}: {{{{{ref}}}}} is not an earlier step or one of {', '.join(HOOK_BUILTINS if hook else BUILTINS[:1] if timer else BUILTINS)}")


def flat(steps: list[Entry]) -> Iterator[Entry]:
    """Every tool and agent step, branches included."""
    for st in steps:
        if "if" in st:
            yield from flat(st["then"] + st.get("else", []))
        else:
            yield st


def reads(steps: list[Entry], root: pathlib.Path) -> dict[str, list[str]]:
    """{step id: what its result holds, untrusted, private and/or confidential} of the tool and agent steps (ADR 0048)."""
    import hosted
    tools = {t["name"]: mcp.run_flow(s, t) for s in mcp.load_all(root) for t in s["tools"]}
    flow = lambda st: tools[st["tool"]] if "tool" in st else [x for f in hosted.flows(root, st["agent"]).values() for x in f]
    return {st["id"]: sorted(set(flow(st)) - {"egress", "asks"}) for st in flat(steps) if "tool" in st or "agent" in st}


def runtime(loaded: dict[str, Entry], root: pathlib.Path = ROOT) -> str:
    """What the runner reads: each workflow under its model name."""
    return json.dumps({"_generated": "by platform/catalog/workflows.py from tenants/contoso/workflows/: edit those, then run platform/catalog/hosted.py",
                       "workflows": {PREFIX + n: {"name": n, **{k: w[k] for k in ("description", "groups", "maxSteps", "steps", "tool") if k in w},
                                                "reads": reads(w["steps"], root),
                                                **({"schedule": w["trigger"]["schedule"]} if scheduled(w) and not webhook(w) else {}),
                                                **({"webhook": webhook(w)} if webhook(w) else {})}
                                     for n, w in loaded.items()}},
                      indent=2, ensure_ascii=False) + "\n"


HOOKS_HOST = "api.lab.xmunoz.dev"


def hooks_manifest() -> str:
    """The public path of the webhook workflows: POST api.lab/hooks/<name> -> the runner's hook port. The runner
    answers 404 to any other name and checks the signature itself; nothing else of it has a route."""
    return f"""# GENERATED by platform/catalog/hosted.py from tenants/contoso/workflows/: edit that, then run it.
# Webhook workflows: public-gateway sends POST {HOOKS_HOST}/hooks/<name> to the runner's hook port ({HOOK_PORT}), which
# serves /hooks/<name> only and runs a workflow after checking the request's signature. Every other path of the runner
# (chat, /mcp, the run history) has no route and no policy for the proxy; other api.lab paths keep their own routes.
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: {{name: public-gateway-hooks, namespace: platform}}
spec:
  parentRefs: [{{name: public-gateway, sectionName: https}}]
  hostnames: [{HOOKS_HOST}]
  rules:
    - matches:
        - path: {{type: PathPrefix, value: /hooks/}}
          method: POST
      # Cross-namespace: the ReferenceGrant below allows it (ADR 0015).
      backendRefs: [{{name: {RUNNER}, namespace: agents, port: {HOOK_PORT}}}]
---
apiVersion: gateway.networking.k8s.io/v1
kind: ReferenceGrant
metadata: {{name: public-gateway-hooks, namespace: agents}}
spec:
  from:
    - {{group: gateway.networking.k8s.io, kind: HTTPRoute, namespace: platform}}
  to:
    - {{group: "", kind: Service, name: {RUNNER}}}
---
# The public-gateway proxy may send to the runner's hook port (its own policy, platform/edge/public-gateway, allows the
# rest; policies add up).
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {{name: public-gateway-to-{RUNNER}-hooks, namespace: platform}}
spec:
  podSelector:
    matchLabels: {{gateway.networking.k8s.io/gateway-name: public-gateway}}
  policyTypes: [Egress]
  egress:
    - to:
        - namespaceSelector: {{matchLabels: {{kubernetes.io/metadata.name: agents}}}}
          podSelector: {{matchLabels: {{app: {RUNNER}}}}}
      ports: [{{port: {HOOK_PORT}, protocol: TCP}}]
"""


def outputs(root: pathlib.Path = ROOT) -> dict[str, str]:
    """Path -> wanted text of the generated files (none without workflows)."""
    import hosted
    loaded = load(root)
    if not loaded:
        return {}
    intro = f"""# Workflows (ADR 0042): the runner workflow.py as an OpenAI-style /v1/chat/completions on :8080 that
# acts as the caller, one model workflow-<name> per tenants/contoso/workflows/<name>.yaml, and workflow-approvals, where people decide. It exchanges the
# caller's aud {RUNNER} token at Keycloak (its confidential client {RUNNER}, which it signs in to with its pod's
# service-account token, audience {hosted.ISSUER}: no Secret) for their aud lab-gateway
# token, and runs each step with it: /mcp tools and hosted agents on lab-gateway's listener http. After an
# approval step the steps run as the approver, and a timer runs as the runner's own client (role {RUNNER_ROLE}); parked
# runs are kept on a claim. The same pod serves the `workflows` MCP server (list_pending_approvals, approve, reject, my_runs, and the tools with `starts`) behind lab-gateway's /mcp.
"""
    names = [PREFIX + n for n in chat(loaded)]  # a scheduled workflow is never a model
    hooks = sorted(n for n, w in loaded.items() if webhook(w))
    out = {f"{OUT}/workflows.yaml": hosted.manifest(RUNNER, {}, runtime="workflow.py", intro=intro, models=names, state=STATE, hooks=hooks)
           + hosted.gateway_model(PREFIX + APPROVALS, RUNNER, web_only=True),
           f"{OUT}/catalog.json": runtime(loaded, root)}
    if hooks:
        out[f"{OUT}/hooks.yaml"] = hooks_manifest()
    return out


def main() -> None:
    try:
        load()
    except mcp.CatalogError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
