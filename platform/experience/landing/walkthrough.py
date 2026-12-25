"""The landing page's walkthrough: one invented question, step by step, for two people of realm contoso.

What each of them gets is computed, not written: the tool from the catalog and their groups, the rows by
contoso-hr's own filter over the fake HR data. No script: radio buttons switch the person, CSS plays the steps.
"""
import datetime
import html
import importlib.util
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent.parent
HR_CODE = "tenants/contoso/systems/contoso-hr/app/hr.py"  # slice-ok: a generator; the page shows what the HR system's own filter returns
HR_DATA = "tenants/contoso/systems/fake-contoso/hr"  # slice-ok: a generator; the fake HR data
PEOPLE = ["marta", "ana"]
AGENT = "contoso-assistant"
QUESTION = "Who is absent next week?"
ASKED = datetime.date(2026, 12, 21)  # the example's Monday: the fake absences have fixed dates
TOOLS = ["get_team_absences", "get_my_absences"]  # what answers the question, the wider one first

CSS = """
.walk{margin:12px 0 8px;padding:18px 20px;background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:0 1px 2px rgb(16 24 40/.05)}
.walk>input{position:absolute;opacity:0}
.walk>label{display:inline-block;margin:0 6px 14px 0;padding:6px 16px;border:1px solid var(--line);border-radius:999px;color:var(--muted);font-weight:600;cursor:pointer}
.walk>input:checked+label{background:var(--link);border-color:var(--link);color:var(--card)}
.walk>input:focus-visible+label{outline:3px solid var(--link);outline-offset:2px}
.path{display:none;margin:0;padding:0;list-style:none}
.path>li{position:relative;padding:0 0 20px 46px}
.path>li:last-child{padding-bottom:0}
.path>li::before{content:"";position:absolute;left:14px;top:30px;bottom:0;width:2px;background:var(--line);transform-origin:top}
.path>li:last-child::before{display:none}
.num{position:absolute;left:0;top:0;width:30px;height:30px;border-radius:50%;background:var(--pill);color:var(--pill-fg);font-weight:700;line-height:30px;text-align:center}
.path h3{margin:0;font-size:16px;line-height:30px} .path p{margin:2px 0 6px}
.by{font-size:13px}
.say{max-width:560px;padding:10px 14px;border-radius:12px;background:var(--pill);color:var(--fg)} .say ul{margin:4px 0;padding-left:20px}
@media (prefers-reduced-motion:no-preference){
.path>li{animation:step .5s ease-out both} .path>li::before{animation:line .7s ease-in both}
@keyframes step{from{opacity:0;transform:translateY(10px)}} @keyframes line{from{transform:scaleY(0)}}
""" + "".join(f".path>li:nth-child({i + 1}){{animation-delay:{i * 1.2:.1f}s}} .path>li:nth-child({i + 1})::before{{animation-delay:{i * 1.2 + .5:.1f}s}}\n"
              for i in range(5)) + "}\n" + "".join(f"#as-{p}:checked~#walk-{p}{{display:block}}\n" for p in PEOPLE)


def hr_system(root=ROOT):
    """contoso-hr's data rules (its hr.py) over the fake HR data."""
    spec = importlib.util.spec_from_file_location("contoso_hr_rules", root / HR_CODE)
    hr = importlib.util.module_from_spec(spec)
    before = os.environ.get("HR_DATA")
    os.environ["HR_DATA"] = str(root / HR_DATA)  # read when the module loads
    try:
        spec.loader.exec_module(hr)
    finally:
        os.environ.pop("HR_DATA") if before is None else os.environ.update(HR_DATA=before)
    return hr


def offered(tools, groups):
    """The tools for the question that the gateway offers the agent for a person in these groups."""
    by_name = {t["name"]: t for t in tools}
    return [n for n in TOOLS if n in by_name and AGENT in by_name[n]["agents"] and set(by_name[n]["roles"]) & set(groups)]


def absences(hr, tool, user, groups):
    """(whose rows the HR system returns, those of the week after ASKED) for one person's call."""
    monday = ASKED + datetime.timedelta(days=7 - ASKED.weekday())
    week = (monday.isoformat(), (monday + datetime.timedelta(days=6)).isoformat())
    if tool == "get_my_absences":
        scope, rows = "only the caller's own absences", hr.my_absences(user)
    else:
        scope = "every team's absences, because the caller is in group hr" if "hr" in groups else "the absences of the caller's direct reports"
        try:
            rows = hr.team_absences(user, set(groups))
        except hr.Forbidden:
            scope, rows = "nothing: the caller has no direct reports", []
    return scope, [r for r in rows if r["from"] <= week[1] and r["to"] >= week[0]]


def steps(user, groups, tools, hr):
    """[(title, component, enterprise equivalent, HTML)] of one person's request."""
    e = html.escape
    name, can = e(hr.EMPLOYEES[user]["name"].split()[0]), offered(tools, groups)
    codes = lambda names: " ".join(f"<code>{e(n)}</code>" for n in names)
    if can:
        scope, rows = absences(hr, can[0], user, groups)
        call = f"The assistant calls <code>{e(can[0])}</code>. The HR system checks the token again and returns {e(scope)}."
        found = "".join(f"<li>{e(r['name'])}: {e(r['type'])}, {e(r['from'])} to {e(r['to'])} ({e(r['status'])})</li>" for r in rows)
        answer = (f"Next week:<ul>{found}</ul>" if rows else "Nobody I can see is absent next week.") + (
            " I can only see your own absences." if can[0] == "get_my_absences" else "")
    else:
        call, answer = "The assistant has no tool to call.", "I have no access to absences for you."
    return [
        ("Login", "Keycloak", "Microsoft Entra ID",
         f"<p>{name} signs in to the chat. The token says who is asking and their groups: {codes(groups)}.</p>"
         f'<p class="say">{e(QUESTION)}</p>'),
        ("Token exchange", "lab-gateway and Keycloak", "API Management with the on-behalf-of flow",
         f"<p>The gateway swaps {name}'s token for one that only <code>{e(AGENT)}</code> accepts. The agent now acts as {name}, "
         "never as itself.</p>"),
        ("Guardrail", "lab-gateway and its guardrails webhook", "Azure AI Language PII and Prompt Shields",
         "<p>Before the question reaches a model, it is checked. This one holds nothing personal and passes. The gateway would "
         "refuse a card number, and the webhook would mask a private email address.</p>"),
        ("Tool call", "MCP gateway and contoso-hr", "API Management in front of an HR system",
         f"<p>The gateway offers only the tools {name}'s groups allow. For this question: {codes(can) or 'none'}.</p><p>{call}</p>"),
        ("Answer", AGENT, "Copilot agent", f'<div class="say">{answer}</div>'),
    ]


def section(users, tools, root=ROOT):
    """The walkthrough's HTML; `users`: [(username, groups)], `tools`: the catalog's."""
    hr, groups, e = hr_system(root), dict(users), html.escape
    pick = "\n".join(f'<input type="radio" name="as" id="as-{p}"{" checked" if p == PEOPLE[0] else ""}><label for="as-{p}">'
                     f"As {e(hr.EMPLOYEES[p]['name'].split()[0])} ({e(hr.EMPLOYEES[p]['title'])})</label>" for p in PEOPLE)
    paths = "\n".join(f'<ol class="path" id="walk-{p}">\n' + "\n".join(
        f'<li><span class="num" aria-hidden="true">{i}</span><h3>{e(title)}</h3>{body}<small class="by">Done by <b>{e(by)}</b> · like {e(like)}</small></li>'
        for i, (title, by, like, body) in enumerate(steps(p, groups[p], tools, hr), 1)) + "\n</ol>" for p in PEOPLE)
    return f"""<h2>One request, step by step</h2>
<p>Example: an invented question, asked on {ASKED}, with fake HR data. Switch the person: same question, other answer.</p>
<div class="walk">
{pick}
{paths}
</div>"""
