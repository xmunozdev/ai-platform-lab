"""A portal PR says in words what it changes, and asks for the owner's label exactly when Guard will."""
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "app"))
import changes  # noqa: E402
import describe  # noqa: E402

LEAVE = [{"id": "mine", "tool": "get_my_absences"},
         {"id": "approval", "approval": {"role": "manager", "text": "Leave for {{requester}} from {{start}}"}},
         {"id": "book", "tool": "book_absence", "args": {"employee": "{{requester}}", "approver": "{{approver}}"}},
         {"id": "check", "if": {"step": "book", "contains": "ok"}, "then": [{"id": "tell", "agent": "helper", "ask": "Sum up\n{{book}}"}]}]


class Describe(unittest.TestCase):
    def test_a_workflow_reads_as_sentences_with_who_starts_it_and_as_whom_each_step_runs(self):
        text = describe.workflow("leave", {"trigger": "chat", "steps": LEAVE}, {"employee": {"groups": ["staff"], "workflows": ["leave"]}, "x": {}})
        self.assertEqual(text.splitlines(), [
            "**Who starts it:** people in group `staff`, from chat.", "", "**Steps**",
            "1. `mine`: calls the tool `get_my_absences`, as the person who asked.",
            "2. `approval`: waits until someone else, of group `manager`, approves “Leave for the person who asked from the start date”.",
            "3. `book`: calls the tool `book_absence` with employee = the person who asked, approver = the person who approved, as the manager who approved.",
            "4. `check`: if the result of `book` contains “ok”:",
            "   1. `tell`: asks the agent `helper` “Sum up the result of `book`”, as the manager who approved."])
        timer = describe.workflow("t", {"trigger": {"schedule": "0 2 * * *"}, "steps": LEAVE[:1]}, {})
        self.assertIn("a timer, `0 2 * * *`", timer)
        self.assertIn("as the workflow runner", timer)

    def test_a_workflow_in_git_can_be_described(self):
        roles = changes.mcp.read_yaml((ROOT / changes.mcp.ROLES).read_text())["roles"]
        for p in ROOT.glob(changes.workflow_path("*")):
            self.assertIn("**Steps**\n1. ", describe.workflow(p.stem, changes.mcp.read_yaml(p.read_text()), roles), p)

    def test_the_change_is_apart_from_the_generated_files_and_says_why_it_waits(self):
        flow, out = changes.workflow_path("leave"), "platform/experience/open-webui/manifests/models.json"
        body = describe.pr_body("New workflow.", {out: "", flow: "", changes.mcp.ROLES: ""}, "employees may run it", "o@lab")
        self.assertIn(f"**What you changed:** `{changes.mcp.ROLES}`, `{flow}`\n", body)
        self.assertIn(f"no need to read:** `{out}`\n", body)
        self.assertIn("**Needs your `human-approved`:** employees may run it.", body)
        budget = describe.pr_body("Budget: 1 → 2.", {changes.BUDGET_FILE: ""}, "", "o@lab")
        self.assertIn(f"**What you changed:** `{changes.BUDGET_FILE}`", budget)
        self.assertFalse("human-approved" in budget or "Generated" in budget, budget)

    def test_it_asks_for_the_label_exactly_when_guard_does(self):
        files = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split()
        globs = (*changes.CATALOG_GLOBS, *changes.HOSTED_GLOBS, *changes.LANDING_GLOBS, changes.BUDGET_FILE)
        can_change = [f for f in files if any(changes.matches(f, g) for g in globs) and "/tools/" not in f and not f.endswith(("mcp-server.yaml", "lab-admin.json"))]
        guard = subprocess.run(["bash", "-c", ". scripts/lib/guarded.sh; guarded_paths"], cwd=ROOT, input="\n".join(can_change), capture_output=True, text=True).stdout.split()
        self.assertIn(changes.mcp.ROLES, guard)
        self.assertEqual(sorted(describe.needs_approval(can_change)), sorted(guard))


class Summary(unittest.TestCase):
    def test_a_draft_reads_back_even_with_a_step_unfinished(self):
        steps = [{"id": "book", "tool": "book_absence"}, {"id": "check", "if": {"step": "", "contains": ""}, "then": []}]
        self.assertEqual(describe.summary("schedule", steps), "On the timer:\n1. book: calls the tool book_absence, as the workflow runner.\n"
                         "2. check: if the result of  contains “”:")


if __name__ == "__main__":
    unittest.main()
