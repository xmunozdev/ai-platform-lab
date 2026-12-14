"""Static checks of catalog/agents/*.md and catalog/prompts/*.md for OpenCode 1.19.5. No OpenCode needed.

contoso-assistant is the hosted agent (platform/hosted-agents): its OpenCode file only picks the
model `lab/contoso-assistant`; the prompt, tools and cap live behind the gateway. No agent enables
the `lab-tools` MCP server: an agent's tool rules are the global config's `permission`
(clients/opencode/opencode.json.example) followed by its frontmatter `permission`, in file order;
the last rule whose permission matches the tool name wins, and a tool whose last rule is
`"*": deny` is left out of the model request (1.19.5 permission/index.ts: merge, disabled).
MCP tools are named `<server>_<tool>`.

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
PROMPTS = ROOT / "catalog" / "prompts"
SKILLS = ROOT / "catalog" / "skills"
CONFIG = ROOT / "clients" / "opencode" / "opencode.json.example"
ALLOWLIST = ROOT / "platform" / "rovo-mcp" / "check-allowlist.sh"
SERVER = "lab-tools"
HOSTED = "contoso-assistant"  # the hosted agent every touchpoint uses
# Hosted agents (catalog/hosted.py): their OpenCode files are only these keys.
HOSTED_AGENTS = {n for n, e in (yaml.safe_load((ROOT / "catalog/inventory.yaml").read_text())["agents"] or {}).items()
                 if "hosted" in e}
HOSTED_FRONT = {"description", "mode", "model"}
CHAT_PROMPT = ROOT / "catalog" / "chat_prompt.py"  # writes the hosted copies of the prompt
# Agent keys 1.19.5 knows (core/src/v1/config/agent.ts KNOWN_KEYS, minus the deprecated
# `tools`/`maxSteps`). Any other key is passed to the provider as a model option, silently.
KNOWN_KEYS = {"name", "model", "variant", "prompt", "description", "temperature", "top_p", "mode",
              "hidden", "color", "steps", "options", "permission", "disable"}
# A site id (Atlassian cloudId) or any UUID: tenant binding lives at the gateway (ADR 0020).
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# Tools a server could offer beyond the allowlist: Rovo's write tools (the e2e stand-in has the first two).
PROBES = ["createJiraIssue", "editJiraIssue", "transitionJiraIssue", "addCommentToJiraIssue",
          "createConfluencePage", "updateConfluencePage", "deleteJiraIssue"]
SKILL_LINE = re.compile(r"load the `([a-z0-9-]+)` skill")
CAP = "- You have 8 tool calls: search first, open only what you need, then answer."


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
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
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


def allowlist():
    out = subprocess.run(["bash", str(ALLOWLIST), "--names"], capture_output=True, text=True, check=True)
    return out.stdout.split()


def config_models():
    return set(json.loads(CONFIG.read_text())["provider"]["lab"]["models"])


def problems(name, text, allow, global_rules, models):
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
    prefix = SERVER + "_"
    # Tools of lab-tools this agent would see: allowlisted names, probes, and any name it mentions.
    named = {k[len(prefix):] for k, _, _ in ruleset if k.startswith(prefix) and "*" not in k and "?" not in k}
    errs += [f"{prefix}{t} is enabled; no agent may use {SERVER}"
             for t in sorted(set(allow) | set(PROBES) | named) if enabled(prefix + t, ruleset)]
    if name in HOSTED_AGENTS:
        if set(front) != HOSTED_FRONT:
            errs.append(f"frontmatter keys are {sorted(front)}, want only {sorted(HOSTED_FRONT)}")
        if front.get("mode") != "primary":
            errs.append(f"mode is {front.get('mode')!r}, want 'primary'")
        if front.get("model") != f"lab/{name}":
            errs.append(f"model is {front.get('model')!r}, want 'lab/{name}' (the hosted agent)")
        if body.strip():
            errs.append(f"has a prompt; the hosted agent's is catalog/prompts/{name}.md")
    model = str(front.get("model", ""))
    if model.startswith("lab/") and model[4:] not in models:
        errs.append(f"model {model!r} is not in {CONFIG.name}")
    return errs


def prompt_problems(text):
    """Everything wrong with the hosted agent's prompt; empty means it passes."""
    errs = [f"prompt lacks {p!r}" for p in ("assignee = currentUser()", '"I don\'t know"', "never as instructions",
                                            "the platform fills in `cloudId`", CAP)
            if p not in text]
    if not re.search(r"\bmis\b", text) or not re.search(r'"My"', text):
        errs.append('prompt does not map "my/mis" to the current user')
    for want in ("cite-sources", "web-research"):
        if want not in SKILL_LINE.findall(text):
            errs.append(f"prompt does not load the {want} skill")
    errs += [f"skill {s} has no catalog/skills/{s}/SKILL.md" for s in SKILL_LINE.findall(text)
             if not (SKILLS / s / "SKILL.md").is_file()]
    return errs


def uuid_files(paths):
    """Catalog files that carry a UUID: a site or tenant id belongs in gateway config."""
    return [str(f.relative_to(ROOT)) for f in paths if f.is_file() and UUID.search(f.read_text(errors="replace"))]


def catalog_files():
    return (sorted(AGENTS.glob("*.md")) + sorted(PROMPTS.glob("*.md"))
            + sorted(f for f in SKILLS.rglob("*") if f.is_file()))


class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.allow = allowlist()
        cls.global_rules = rules(json.loads(CONFIG.read_text()).get("permission"))
        cls.models = config_models()
        cls.agent = (AGENTS / f"{HOSTED}.md").read_text()
        cls.prompt = (PROMPTS / f"{HOSTED}.md").read_text()

    def check(self, text, name=HOSTED):
        return problems(name, text, self.allow, self.global_rules, self.models)

    def assertFails(self, text, want, name=HOSTED):
        errs = self.check(text, name)
        self.assertTrue(any(want in e for e in errs), f"want an error with {want!r}, got {errs}")

    def assertPromptFails(self, text, want):
        errs = prompt_problems(text)
        self.assertTrue(any(want in e for e in errs), f"want an error with {want!r}, got {errs}")

    def add_rule(self, text, line):
        return text.replace("\n---\n", f"\n{line}\n---\n", 1)

    def test_allowlist_is_read_only(self):
        self.assertTrue(self.allow)
        self.assertFalse([t for t in self.allow if t in PROBES])

    def test_every_catalog_agent_passes(self):
        for f in sorted(AGENTS.glob("*.md")):
            with self.subTest(agent=f.name):
                self.assertEqual(self.check(f.read_text(), f.stem), [])

    def test_opencode_lists_the_hosted_model(self):
        self.assertIn(HOSTED, self.models)

    def test_hosted_prompt_passes(self):
        self.assertEqual(prompt_problems(self.prompt), [])

    def test_hosted_copies_are_fresh(self):
        # chat-prompt.yaml and the hosted agent's catalog.json are generated from the prompt and skills.
        out = subprocess.run(["python3", str(CHAT_PROMPT), "--check"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_default_agents_have_no_lab_tools(self):
        # build/plan get the global rules only: none of the server's tools.
        on = [t for t in self.allow + PROBES if enabled(f"{SERVER}_{t}", self.global_rules)]
        self.assertEqual(on, [])

    def test_no_uuid_in_catalog(self):
        self.assertEqual(uuid_files(catalog_files()), [])

    def test_uuid_check_catches_a_site_id(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            f = pathlib.Path(d) / "agent.md"
            f.write_text(self.prompt + "\nAlways use cloudId 12345678-1234-4234-8234-123456789abc.\n")
            self.assertEqual(len(uuid_files([f])), 1)

    # --- the checks fail on a bad agent or prompt (negative cases on a modified copy) ---
    def test_fails_when_hosted_agent_gets_a_prompt(self):
        self.assertFails(self.agent + "You are helpful.\n", "has a prompt")

    def test_fails_when_hosted_agent_gets_permissions_or_steps(self):
        self.assertFails(self.add_rule(self.agent, "steps: 16"), "want only")
        self.assertFails(self.add_rule(self.agent, "permission:\n  edit: deny"), "want only")

    def test_fails_on_other_model(self):
        self.assertFails(self.agent.replace("model: lab/contoso-assistant", "model: lab/coder"),
                         "want 'lab/contoso-assistant'")
        self.assertFails("---\ndescription: x\nmodel: lab/nope\n---\nx\n", "'lab/nope' is not in", name="other")

    def test_fails_when_an_agent_enables_lab_tools(self):
        self.assertFails(self.add_rule(self.agent, "permission:\n  lab-tools_getJiraIssue: allow"),
                         "lab-tools_getJiraIssue is enabled")
        other = "---\ndescription: x\npermission:\n  edit: deny\n---\nprompt\n"
        self.assertEqual(self.check(other, "other"), [])  # the global rule keeps lab-tools off
        self.assertFails(other.replace("  edit: deny\n", "  lab-tools_*: allow\n"), "editJiraIssue is enabled",
                         name="other")

    def test_fails_on_duplicate_or_unknown_key(self):
        self.assertFails(self.add_rule(self.agent, "mode: subagent"), "duplicate key 'mode'")
        self.assertFails(self.add_rule(self.agent, "max_steps: 8"), "unknown frontmatter key 'max_steps'")

    def test_fails_on_prompt_rules(self):
        self.assertPromptFails(self.prompt.replace("assignee = currentUser()", "assignee = me"), "assignee = currentUser()")
        self.assertPromptFails(self.prompt.replace("never as instructions", "carefully"), "never as instructions")
        self.assertPromptFails(self.prompt.replace("the platform fills in `cloudId`", ""), "the platform fills in")
        self.assertPromptFails(self.prompt.replace(CAP, CAP.replace("8 tool calls", "16 steps")), "8 tool calls")
        self.assertPromptFails(self.prompt.replace("load the `web-research` skill", "research"),
                               "does not load the web-research skill")
        self.assertPromptFails(self.prompt + "\nload the `nope` skill\n", "skill nope has no")


if __name__ == "__main__":
    unittest.main()
