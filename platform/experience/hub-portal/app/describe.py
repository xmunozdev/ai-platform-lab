"""A change in plain words, for the PR the owner approves: a workflow's steps as sentences, and which files are the change
and which are generated from it. Pure functions over what the forms made."""
import re

REF = re.compile(r"\{\{\s*([\w-]+)\s*\}\}")
VALUES = {"requester": "the person who asked", "input": "their message", "start": "the start date", "end": "the end date",
          "approver": "the person who approved", "issue": "the Jira issue's key"}
# What a person writes; every other file a form changes is a generator's output.
AUTHORED = re.compile(r"^tenants/[^/]+/(roles\.yaml|(agents|workflows)/.+)$|/agentgateway/manifests/agent-budget\.yaml$")
# The guarded files a form can change (scripts/lib/guarded.sh has the full list): their PR waits for the owner's label.
GUARDED = re.compile(r"^tenants/[^/]+/(roles\.yaml|agents/[^/]+\.yaml)$|/tool-allowlist\.yaml$|/realms/(contoso|agents)\.json$")
NOT_GUARDED = re.compile(r"/agents/inventory\.yaml$")


def line(text):
    return " ".join(str(text).split())


def value(text):
    """A step's text with its {{names}} in plain words."""
    text = line(text)
    return REF.sub(lambda m: VALUES.get(m[1], f"the result of `{m[1]}`"), text)


def sentences(steps, who, depth=0):
    """Markdown list lines of steps as in the YAML, each with as whom it runs (`who`, until an approval changes it)."""
    out = []
    for n, st in enumerate(steps, 1):
        pad = "   " * depth + f"{n}. "
        if "tool" in st:
            args = ", ".join(f"{k} = {value(v)}" for k, v in st.get("args", {}).items())
            out.append(f"{pad}`{st['id']}`: calls the tool `{st['tool']}`{' with ' + args if args else ''}, as {who}.")
        elif "agent" in st:
            out.append(f"{pad}`{st['id']}`: asks the agent `{st['agent']}` “{value(st['ask'])}”, as {who}.")
        elif "approval" in st:
            role = st["approval"]["role"]
            out.append(f"{pad}`{st['id']}`: waits until someone else, of group `{role}`, approves “{value(st['approval']['text'])}”.")
            who = f"the {role} who approved"
        else:
            out.append(f"{pad}`{st['id']}`: if the result of `{st['if']['step']}` contains “{line(st['if']['contains'])}”:")
            out += sentences(st["then"], who, depth + 1)
            if st.get("else"):
                out += ["   " * depth + "   otherwise:", *sentences(st["else"], who, depth + 1)]
    return out


def summary(trigger, steps):
    """The canvas's draft read back as plain text; `trigger`: chat, schedule or webhook."""
    start, who = {"chat": ("When someone asks in chat:", "the person who asked"), "schedule": ("On the timer:", "the workflow runner"),
                  "webhook": ("When the webhook arrives:", "the workflow runner")}[trigger]
    return "\n".join([start, *sentences(steps, who)]).replace("`", "")


def workflow(name, flow, roles):
    """Who starts the workflow (a file's parsed YAML) and its steps. `roles`: roles.yaml's."""
    trigger, who = flow["trigger"], "the workflow runner"
    if trigger == "chat":
        groups = sorted({g for r in roles.values() if name in (r.get("workflows") or []) for g in r.get("groups") or []})
        start, who = f"people in group {', '.join(f'`{g}`' for g in groups) or '(none yet)'}, from chat", "the person who asked"
    elif "schedule" in trigger:
        start = f"nobody: a timer, `{trigger['schedule']}` (UTC)"
    else:
        start = f"a webhook from {trigger['webhook']}"
    return "\n".join([f"**Who starts it:** {start}.", "", "**Steps**", *sentences(flow["steps"], who)])


def needs_approval(files):
    return [p for p in files if GUARDED.search(p) and not NOT_GUARDED.search(p)]


def pr_body(what, files, why, user):
    """The PR's description: what changes, why it waits for the owner (if it does), and what to read."""
    listed = lambda ps: ", ".join(f"`{p}`" for p in ps)
    mine = [p for p in sorted(files) if AUTHORED.search(p)]
    rest = [p for p in sorted(files) if p not in mine]
    out = [what]
    if needs_approval(files):
        out.append(f"**Needs your `human-approved`:** {why or 'it changes who may use what'}.")
    if mine:
        out.append(f"**What you changed:** {listed(mine)}")
    if rest:
        out.append(f"**Generated from it, no need to read:** {listed(rest)}")
    return "\n\n".join([*out, "Opened by the hub portal (ADR 0029).", f"Portal-User: {user}"])
