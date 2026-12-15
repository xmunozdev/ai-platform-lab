"""The portal's change forms as file edits (ADR 0029): pure functions from a snapshot of main
(read(path) -> text, paths) to {path: new text}, or Refused with a message for the owner.

- Agents' daily token budget: the one bucket line of the gateway's agent budget policy.
- Users' daily token budget: the default line of the same policy, and per-user overrides (one
  condition block per username, above the default). The username must be a user of contoso.
- A role on a catalog tool: the tool's line in catalog/mcp/<server>.yaml, then every output
  catalog/mcp.py generates from the catalog, with its validation (no write tool, valid roles).
  The role must be a realm role of contoso.
"""
import importlib.util
import json
import math
import pathlib
import re
import sys
import tempfile


def _load_mcp():
    """catalog/mcp.py: next to this file in the image, else in the repo checkout. Loaded by path, so
    no installed package named mcp shadows it."""
    here = pathlib.Path(__file__).resolve().parent
    path = here / "mcp.py"
    if not path.is_file():
        path = here.parents[2] / "catalog" / "mcp.py"
    spec = importlib.util.spec_from_file_location("catalog_mcp", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mcp = _load_mcp()

BUDGET_FILE = "platform/agentgateway/manifests/agent-budget.yaml"
REALM_FILE = "platform/keycloak/manifests/realms/contoso.json"
BUCKET = re.compile(r"\{key: jwt\.sub, tokens: (\d+), burst: (\d+), unit: Hours\}(?=  # agents$)", re.M)
USERS = re.compile(r"\{key: jwt\.sub, tokens: (\d+), burst: (\d+), unit: Hours\}(?=  # users$)", re.M)
DEFAULT_AT = re.compile(r"^        # Users: .*\n", re.M)  # override blocks go right above this comment
# One user's override block, as user_block writes it.
OVERRIDE = re.compile(
    r'^        - condition: has\(jwt\.preferred_username\) && jwt\.preferred_username == "([a-z0-9._-]+)"'
    r' && !request\.path\.startsWith\("/mcp"\)\n {10}policy:\n {12}local:\n'
    r' {14}- \{key: jwt\.sub, tokens: (\d+), burst: (\d+), unit: Hours\}  # user \1\n', re.M)
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
MAX_BUDGET = 100_000_000
# Catalog inputs and generated files catalog/mcp.py reads (plus the kagent manifests the inventory names).
CATALOG_GLOBS = ("catalog/mcp/*.yaml", "catalog/agents/*.md", "catalog/skills/*/SKILL.md", "catalog/inventory.yaml", mcp.SCHEMA,
                 "catalog/README.md", f"{mcp.MANIFESTS}/*.yaml", mcp.PORTAL)


class Refused(Exception):
    """Invalid input: shown to the owner, no PR is opened."""


def daily(text):
    """The agents' daily token budget (tokens + burst of the hourly bucket) in the policy file."""
    m = BUCKET.findall(text)
    if len(m) != 1:
        raise Refused(f"{BUDGET_FILE}: expected one token bucket line, found {len(m)}")
    return int(m[0][0]) + int(m[0][1])


def tokens(value):
    """A valid daily budget from form input, else Refused."""
    try:
        value = int(str(value).strip())
    except ValueError:
        raise Refused("the budget must be a whole number of tokens") from None
    if not 0 < value <= MAX_BUDGET:
        raise Refused(f"the budget must be above 0 and at most {MAX_BUDGET} tokens a day")
    return value


def bucket(value):
    """A daily budget of `value` tokens: a bucket of `value` refilled by value / 24 (rounded up)
    every hour, as the policy file explains."""
    hourly = math.ceil(value / 24)
    return f"{{key: jwt.sub, tokens: {hourly}, burst: {value - hourly}, unit: Hours}}"


def budget_change(read, value):
    """{BUDGET_FILE: text} with an agents' daily budget of `value` tokens."""
    value = tokens(value)
    text = read(BUDGET_FILE)
    old = daily(text)
    if value == old:
        raise Refused(f"the budget is already {old} tokens a day")
    return old, {BUDGET_FILE: BUCKET.sub(bucket(value), text)}


def user_budgets(text):
    """(default, {username: daily}) of the users' budgets in the policy file."""
    m = USERS.findall(text)
    if len(m) != 1 or len(DEFAULT_AT.findall(text)) != 1:
        raise Refused(f"{BUDGET_FILE}: expected one '# Users' comment and one '# users' bucket line")
    return int(m[0][0]) + int(m[0][1]), {u: int(t) + int(b) for u, t, b in OVERRIDE.findall(text)}


def user_block(user, value):
    return (f'        - condition: has(jwt.preferred_username) && jwt.preferred_username == "{user}"'
            f' && !request.path.startsWith("/mcp")\n          policy:\n            local:\n'
            f"              - {bucket(value)}  # user {user}\n")


def contoso_users(read):
    """Usernames of realm contoso's people (not service accounts)."""
    return {u["username"] for u in json.loads(read(REALM_FILE)).get("users", []) if not u.get("serviceAccountClientId")}


def known_user(read, user):
    user = user.strip()
    known = contoso_users(read)
    if not USERNAME.match(user) or user not in known:
        raise Refused(f"unknown user {user!r}: realm contoso has {', '.join(sorted(known))}")
    return user


def block_of(text, user):
    return next((m for m in OVERRIDE.finditer(text) if m.group(1) == user), None)


def user_budget_change(read, user, value):
    """(old, {BUDGET_FILE: text}) setting the users' default (user "") or one user's override."""
    value, text = tokens(value), read(BUDGET_FILE)
    default, overrides = user_budgets(text)
    if not user.strip():
        if value == default:
            raise Refused(f"the users' default is already {default} tokens a day")
        return default, {BUDGET_FILE: USERS.sub(bucket(value), text)}
    user = known_user(read, user)
    old = overrides.get(user)
    if value == old:
        raise Refused(f"{user}'s budget is already {old} tokens a day")
    m = block_of(text, user)
    if not m and f'jwt.preferred_username == "{user}"' in text:
        raise Refused(f"{BUDGET_FILE}: {user}'s override isn't in the block shape the form writes")
    if old is None and value == default:
        raise Refused(f"{value} tokens is the users' default: {user} has it without an override")
    if m:
        new = text[:m.start()] + user_block(user, value) + text[m.end():]
    else:
        at = DEFAULT_AT.search(text).start()
        new = text[:at] + user_block(user, value) + text[at:]
    return (default if old is None else old), {BUDGET_FILE: new}


def user_budget_remove(read, user):
    """(old, {BUDGET_FILE: text}) without the user's override: they get the default again."""
    user, text = known_user(read, user), read(BUDGET_FILE)
    user_budgets(text)  # the file has the shape the form edits
    m = block_of(text, user)
    if not m:
        raise Refused(f"{user} has no override (they have the default)")
    return int(m.group(2)) + int(m.group(3)), {BUDGET_FILE: text[:m.start()] + text[m.end():]}


def realm_roles(read):
    return {r["name"] for r in json.loads(read(REALM_FILE))["roles"]["realm"]}


def matches(path, pattern):
    p, q = pathlib.PurePosixPath(path), pathlib.PurePosixPath(pattern)
    return len(p.parts) == len(q.parts) and p.match(pattern)


def catalog_paths(paths, read):
    """The files of main that catalog/mcp.py reads or writes."""
    want = {p for p in paths if any(matches(p, g) for g in CATALOG_GLOBS)}
    if "catalog/inventory.yaml" in want:
        inv = mcp.yaml.safe_load(read("catalog/inventory.yaml")) or {}
        want |= {e["manifest"] for e in (inv.get("agents") or {}).values()
                 if isinstance(e, dict) and e.get("manifest") in paths}
    return sorted(want)


def add_role(text, tool, role):
    """The catalog file's text with `role` appended to the tool's flow-style roles list."""
    line = re.compile(rf"^([ \t]*- \{{name: {re.escape(tool)}, .*?roles: \[)([^\]]*)(\].*)$", re.M)
    found = line.findall(text)
    if len(found) != 1:
        raise Refused(f"tool {tool}: not one '- {{name: {tool}, …, roles: […]}}' line in its catalog file")
    roles = [r.strip() for r in found[0][1].split(",") if r.strip()]
    if role in roles:
        raise Refused(f"tool {tool} already has role {role}")
    return line.sub(lambda m: m.group(1) + ", ".join(roles + [role]) + m.group(3), text)


def role_change(read, paths, tool, role):
    """{path: text} adding `role` to `tool`: its catalog file and the regenerated outputs."""
    role = role.strip()
    if not mcp.ROLE.match(role):
        raise Refused(f"role {role!r}: lower-case words joined by '-'")
    known = realm_roles(read)
    if role not in known:
        raise Refused(f"unknown role {role}: realm contoso has {', '.join(sorted(known))}")
    files = {p: read(p) for p in catalog_paths(paths, read)}
    src = [p for p in files if matches(p, "catalog/mcp/*.yaml") and re.search(rf"\{{name: {re.escape(tool)},", files[p])]
    names = {t.get("name") for p in src for t in (mcp.yaml.safe_load(files[p]) or {}).get("tools") or []}
    if len(src) != 1 or tool not in names:
        raise Refused(f"tool {tool}: not in the catalog")
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        for p, text in files.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text)
        new = {src[0]: add_role(files[src[0]], tool, role)}
        (root / src[0]).write_text(new[src[0]])
        try:
            out = mcp.outputs(mcp.load_all(root), root)
        except (mcp.CatalogError, mcp.yaml.YAMLError) as e:  # a write tool, a bad role list, …
            raise Refused(str(e).replace(tmp + "/", "")) from None
    new.update({p: t for p, t in out.items() if files.get(p) != t})
    return new
