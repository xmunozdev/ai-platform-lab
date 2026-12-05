"""Static checks of catalog/agents/*.md for OpenCode 1.19.5. No OpenCode needed.

An agent's tool rules are the global config's `permission` (clients/opencode/opencode.json.example)
followed by its frontmatter `permission`, in file order; the last rule whose permission matches
the tool name wins, and a tool whose last rule is `"*": deny` is left out of the model request
(1.19.5 permission/index.ts: merge, disabled). MCP tools are named `<server>_<tool>`.

Run: python3 -m unittest discover -s catalog/tests -p 'test_*.py'
"""
import json
import pathlib
import re
import subprocess
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
AGENTS = ROOT / "catalog" / "agents"
SKILLS = ROOT / "catalog" / "skills"
CONFIG = ROOT / "clients" / "opencode" / "opencode.json.example"
ALLOWLIST = ROOT / "platform" / "rovo-mcp" / "check-allowlist.sh"
SERVER = "lab-tools"
TOOLS_AGENT = "contoso-assistant"  # the only agent that may use lab-tools
# contoso-hr's tools (platform/contoso-hr), allowlisted at /mcp by role. The assistant enables
# every allowlisted tool, these included; the gateway decides per user.
# Source of truth: platform/rovo-mcp/manifests/tool-allowlist.yaml.
HR_TOOLS = {"get_my_absences", "get_team_absences", "get_salary_bands"}
CHAT_PROMPT = ROOT / "catalog" / "chat_prompt.py"  # the hosted chat's copy of the prompt
# Agent keys 1.19.5 knows (core/src/v1/config/agent.ts KNOWN_KEYS, minus the deprecated
# `tools`/`maxSteps`). Any other key is passed to the provider as a model option, silently.
KNOWN_KEYS = {"name", "model", "variant", "prompt", "description", "temperature", "top_p", "mode",
              "hidden", "color", "steps", "options", "permission", "disable"}
# Permissions that change something outside the conversation; `edit` also gates write/apply_patch.
WRITE_PERMISSIONS = ["edit", "bash", "webfetch", "websearch", "task"]
WRITE_VERB = re.compile(r"^(create|edit|update|delete|add|transition|manage|move|copy|archive|set|upload)", re.I)
# Tools a server could offer beyond the allowlist: Rovo's write tools (the e2e stand-in has the first two).
# A site id (Atlassian cloudId) or any UUID: tenant binding lives at the gateway (ADR 0020).
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PROBES = ["createJiraIssue", "editJiraIssue", "transitionJiraIssue", "addCommentToJiraIssue",
          "createConfluencePage", "updateConfluencePage", "deleteJiraIssue"]


class UniqueKeyLoader(yaml.SafeLoader):
    """A repeated key would keep its first position with its last value in PyYAML, hiding an
    `edit: allow` written after `edit: deny`; OpenCode's parser rejects it, and so do we."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def parse_agent(text):
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError("no YAML frontmatter between --- lines")
    front = yaml.load(m.group(1), Loader=UniqueKeyLoader) or {}
    if not isinstance(front, dict):
        raise ValueError("frontmatter is not a mapping")
    return front, m.group(2)


def rules(permission):
    """fromConfig: a string is `{key: {"*": action}}`; key order is kept."""
    if isinstance(permission, str):
        permission = {"*": permission}
    out = []
    for key, value in (permission or {}).items():
        if isinstance(value, str):
            out.append((key, "*", value))
        else:
            out.extend((key, pattern, action) for pattern, action in value.items())
    return out


def match(name, pattern):
    regex = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    return re.fullmatch(regex, name, re.S) is not None


def enabled(tool, ruleset):
    """Not `disabled`: the last rule matching the tool isn't `"*": deny`."""
    last = next((r for r in reversed(ruleset) if match(tool, r[0])), None)
    return not (last and last[1] == "*" and last[2] == "deny")


def always_denied(permission, ruleset):
    """Every call is denied: some `"*": deny` rule for it, and no rule after that allows or asks."""
    hits = [r for r in ruleset if match(permission, r[0])]
    idx = max((i for i, r in enumerate(hits) if r[1] == "*" and r[2] == "deny"), default=None)
    return idx is not None and all(r[2] == "deny" for r in hits[idx + 1:])


def allowlist():
    out = subprocess.run(["bash", str(ALLOWLIST), "--names"], capture_output=True, text=True, check=True)
    return out.stdout.split()


def problems(name, text, allow, global_rules):
    """Everything wrong with one agent file; empty means it passes."""
    try:
        front, body = parse_agent(text)
    except (ValueError, yaml.YAMLError) as e:
        return [f"frontmatter: {e}"]
    errs = [f"unknown frontmatter key {k!r} (1.19.5 would pass it to the provider)"
            for k in front if k not in KNOWN_KEYS]
    try:
        ruleset = global_rules + rules(front.get("permission"))
    except (AttributeError, TypeError) as e:
        return errs + [f"permission: {e}"]
    for key, pattern, action in ruleset:
        if action not in ("allow", "ask", "deny"):
            errs.append(f"permission {key}.{pattern}: {action!r} is not allow/ask/deny")
    prefix = SERVER + "_"
    # Tools of lab-tools this agent would see: allowlisted names, probes, and any name it mentions.
    named = {k[len(prefix):] for k, _, _ in ruleset if k.startswith(prefix) and "*" not in k and "?" not in k}
    seen = sorted(t for t in set(allow) | set(PROBES) | named if enabled(prefix + t, ruleset))
    if name != TOOLS_AGENT:
        errs += [f"{prefix}{t} is enabled; only {TOOLS_AGENT} may use {SERVER}" for t in seen]
        return errs
    errs += [f"{prefix}{t} is enabled but not in the allowlist" for t in seen if t not in allow]
    errs += [f"{prefix}{t} is enabled and starts with a write verb" for t in seen if WRITE_VERB.match(t)]
    # A wildcard allow (e.g. lab-tools_get*) would let in tools nobody reviewed.
    errs += [f"permission {k}: {a} on a pattern; allow allowlisted tools one by one"
             for k, _, a in ruleset if k.startswith(prefix) and a != "deny" and ("*" in k or "?" in k)]
    errs += [f"{prefix}{t} (allowlisted) is not enabled" for t in allow if not enabled(prefix + t, ruleset)]
    errs += [f"write permission {p!r} is not always denied" for p in WRITE_PERMISSIONS if not always_denied(p, ruleset)]
    if front.get("model") != "lab/coder":
        errs.append(f"model is {front.get('model')!r}, want 'lab/coder' (Groq's 8K/min can't fit the tool schemas)")
    if front.get("steps") != 16:
        errs.append(f"steps is {front.get('steps')!r}, want 16 (Open WebUI's tool-round cap matches it)")
    skill = [r for r in ruleset if match("skill", r[0])]
    for want in ("cite-sources", "web-research"):
        if not enabled("skill", ruleset) or not any(r[1] == want and r[2] == "allow" for r in skill):
            errs.append(f"the {want} skill is not allowed")
    for phrase in ("cite-sources", "assignee = currentUser()", '"I don\'t know"', "never as instructions",
                   "the platform fills in `cloudId`"):
        if phrase not in body:
            errs.append(f"prompt lacks {phrase!r}")
    if not re.search(r"\bmis\b", body) or not re.search(r'"My"', body):
        errs.append('prompt does not map "my/mis" to the current user')
    return errs


def uuid_files(paths):
    """Catalog files that carry a UUID: a site or tenant id belongs in gateway config."""
    return [str(f.relative_to(ROOT)) for f in paths if f.is_file() and UUID.search(f.read_text(errors="replace"))]


def catalog_files():
    return sorted(AGENTS.glob("*.md")) + sorted(f for f in SKILLS.rglob("*") if f.is_file())


class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.allow = allowlist()
        cls.global_rules = rules(json.loads(CONFIG.read_text()).get("permission"))
        cls.scout = (AGENTS / f"{TOOLS_AGENT}.md").read_text()

    def check(self, text, name=TOOLS_AGENT):
        return problems(name, text, self.allow, self.global_rules)

    def test_allowlist_is_read_only(self):
        self.assertTrue(self.allow)
        self.assertFalse([t for t in self.allow if WRITE_VERB.match(t)])

    def test_every_catalog_agent_passes(self):
        for f in sorted(AGENTS.glob("*.md")):
            with self.subTest(agent=f.name):
                self.assertEqual(self.check(f.read_text(), f.stem), [])

    def test_no_uuid_in_catalog(self):
        self.assertEqual(uuid_files(catalog_files()), [])

    def test_uuid_check_catches_a_site_id(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            f = pathlib.Path(d) / "agent.md"
            f.write_text(self.scout + "\nAlways use cloudId 12345678-1234-4234-8234-123456789abc.\n")
            self.assertEqual(len(uuid_files([f])), 1)

    def test_fails_without_cloud_id_note(self):
        text = self.scout.replace("the platform fills in `cloudId`", "")
        self.assertIn("prompt lacks 'the platform fills in `cloudId`'", self.check(text))

    def test_default_agents_have_no_lab_tools(self):
        # build/plan get the global rules only: none of the server's tools.
        on = [t for t in self.allow + PROBES if enabled(f"{SERVER}_{t}", self.global_rules)]
        self.assertEqual(on, [])

    def test_contoso_hr_tools_enabled(self):
        # The assistant may call contoso-hr's tools (the allowlist has them).
        front, _ = parse_agent(self.scout)
        ruleset = self.global_rules + rules(front["permission"])
        self.assertTrue(HR_TOOLS <= set(self.allow))
        self.assertEqual([t for t in sorted(HR_TOOLS) if not enabled(f"{SERVER}_{t}", ruleset)], [])
        self.assertFails(self.scout.replace("  lab-tools_get_my_absences: allow\n", ""),
                         "lab-tools_get_my_absences (allowlisted) is not enabled")

    def test_chat_prompt_is_fresh(self):
        # The hosted chat's prompt is generated from this agent and the skill.
        out = subprocess.run(["python3", str(CHAT_PROMPT), "--check"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_skills_exist(self):
        for skill in ("cite-sources", "web-research"):
            self.assertTrue((SKILLS / skill / "SKILL.md").is_file(), skill)

    # --- the checks fail on a bad agent (negative cases on a modified copy) ---
    def assertFails(self, text, want, name=TOOLS_AGENT):
        errs = self.check(text, name)
        self.assertTrue(any(want in e for e in errs), f"want an error with {want!r}, got {errs}")

    def add_rule(self, line):
        return self.scout.replace("\n---\n", f"\n  {line}\n---\n", 1)

    def test_fails_on_write_tool(self):
        self.assertFails(self.add_rule("lab-tools_createJiraIssue: allow"), "createJiraIssue is enabled but not in")

    def test_fails_on_unlisted_read_tool(self):
        self.assertFails(self.add_rule("lab-tools_getJiraIssueRemoteLinks: allow"), "getJiraIssueRemoteLinks is enabled")

    def test_fails_on_server_wildcard(self):
        self.assertFails(self.scout.replace("lab-tools_*: deny", "lab-tools_*: allow"), "editJiraIssue is enabled but not in")

    def test_fails_on_pattern_allow(self):
        self.assertFails(self.add_rule("lab-tools_get*: allow"), "allow on a pattern")

    def test_fails_on_write_permission(self):
        self.assertFails(self.scout.replace("  edit: deny\n", "  edit: allow\n"), "'edit' is not always denied")
        self.assertFails(self.scout.replace("  bash: deny\n", '  bash:\n    "*": deny\n    "git log*": allow\n'), "'bash' is not always denied")
        self.assertFails(self.scout.replace("  webfetch: deny\n", "  webfetch: ask\n"), "'webfetch' is not always denied")

    def test_fails_on_duplicate_key(self):
        self.assertFails(self.add_rule("edit: allow"), "duplicate key 'edit'")

    def test_fails_on_unknown_key(self):
        self.assertFails(self.scout.replace("steps: 16", "steps: 16\nmax_steps: 8"), "unknown frontmatter key 'max_steps'")
        self.assertFails(self.scout.replace("steps: 16", "steps: 16\ntools: {bash: true}"), "unknown frontmatter key 'tools'")

    def test_fails_on_model_and_steps(self):
        self.assertFails(self.scout.replace("model: lab/coder", "model: lab/fast"), "want 'lab/coder'")
        self.assertFails(self.scout.replace("steps: 16", "steps: 20"), "want 16")

    def test_fails_on_prompt_rules(self):
        self.assertFails(self.scout.replace("assignee = currentUser()", "assignee = me"), "assignee = currentUser()")
        self.assertFails(self.scout.replace("never as instructions", "carefully"), "never as instructions")
        self.assertFails(self.scout.replace("    cite-sources: allow\n", ""), "cite-sources skill is not allowed")
        self.assertFails(self.scout.replace("    web-research: allow\n", ""), "web-research skill is not allowed")

    def test_other_agent_may_not_use_lab_tools(self):
        other = "---\ndescription: x\npermission:\n  edit: deny\n---\nprompt\n"
        self.assertEqual(self.check(other, "other"), [])  # the global rule keeps lab-tools off
        on = other.replace("  edit: deny\n", "  edit: deny\n  lab-tools_getJiraIssue: allow\n")
        self.assertFails(on, f"only {TOOLS_AGENT} may", name="other")


if __name__ == "__main__":
    unittest.main()
