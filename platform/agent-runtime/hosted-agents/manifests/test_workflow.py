"""workflows/workflow.py against a fake Keycloak and lab-gateway (no network, no model)."""
import base64
import calendar
import http.server
import json
import os
import pathlib
import socket
import sys
import tempfile
import threading
import unittest

os.environ.setdefault("AGENT_NAME", "contoso-assistant")
HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE / "workflows"))
sys.path.insert(0, str(HERE))
import agent  # noqa: E402
import workflow  # noqa: E402
from test_agent import jwt  # noqa: E402  (also points agent.py at a fake pod token)

WF = {"workflow-team": {"name": "team", "groups": ["manager"], "maxSteps": 4, "steps": [
    {"id": "absences", "tool": "get_team_absences"},
    {"id": "found", "if": {"step": "absences", "contains": "ABS-"},
     "then": [{"id": "summary", "agent": "contoso-assistant", "ask": "Summarise: {{absences}}"}],
     "else": [{"id": "none", "agent": "contoso-assistant", "ask": "Say nothing to report."}]}]}}
LEAVE = {"workflow-leave": {"name": "leave", "groups": ["employee"], "maxSteps": 3, "steps": [
    {"id": "approval", "approval": {"role": "manager", "text": "Leave for {{requester}} from {{start}} to {{end}}"}},
    {"id": "book", "tool": "book_absence", "args": {
        "employee": "{{requester}}", "start": "{{start}}", "end": "{{end}}", "requester": "{{requester}}", "approver": "{{approver}}"}}]}}
ASK = [{"role": "user", "content": "Leave from 2027-01-11 to 2027-01-15 please"}]


def token(roles, sub="s-marta", name="marta"):
    part = base64.urlsafe_b64encode(json.dumps({"aud": ["contoso-assistant"], "sub": sub, "preferred_username": name,
                                                "groups": list(roles)}).encode()).decode().rstrip("=")
    return f"h.{part}.s"


class Fake:
    """Keycloak, /mcp and the hosted agent. `roles`/`sub`/`name` are the user's, `listed` the tools /mcp shows them;
    `mcp_calls` are (bearer token, tool, arguments) of every tools/call."""

    def __init__(self, roles=("manager",), listed=("get_team_absences",), rows="ABS-4 luis-report", agent_code=200,
                 sub="s-marta", name="marta"):
        self.roles, self.listed, self.rows, self.agent_code, self.sub, self.name = roles, listed, rows, agent_code, sub, name
        self.asked, self.mcp_calls, self.forms, self.active = [], [], [], True
        self.wf_token = "WORKFLOW-TOKEN"  # what client credentials answer
        self.exchange_code = 200

    def __call__(self, url, data, headers, timeout):
        if url == agent.TOKEN_URL:
            self.forms.append(data.decode())
            if self.exchange_code != 200 and "token-exchange" in data.decode():
                return self.exchange_code, {}, "{}"
            if "grant_type=client_credentials" in data.decode():
                return 200, {}, json.dumps({"access_token": self.wf_token})
            return 200, {}, json.dumps({"access_token": token(self.roles, self.sub, self.name)})
        if url == workflow.INTROSPECT_URL:
            return 200, {}, json.dumps({"active": self.active})
        if url.endswith("/mcp"):
            msg = json.loads(data)
            if msg["method"] == "initialize":
                return 200, {"Mcp-Session-Id": "s"}, '{"jsonrpc":"2.0","id":1,"result":{}}'
            if msg["method"] == "tools/list":
                return 200, {}, json.dumps({"result": {"tools": [{"name": n} for n in self.listed]}})
            if msg["method"] == "tools/call":
                self.mcp_calls.append((headers["Authorization"][7:], msg["params"]["name"], msg["params"]["arguments"]))
                return 200, {}, json.dumps({"result": {"content": [{"type": "text", "text": self.rows}]}})
            return 202, {}, ""
        body = json.loads(data)
        self.asked.append((body["model"], body["messages"][0]["content"]))
        self.agent_reads = body.get("agent_reads")
        if self.agent_code != 200:
            return self.agent_code, {}, "{}"
        return 200, {}, json.dumps({"choices": [{"message": {"content": "agent: " + body["messages"][0]["content"]}}]})


class RunTests(unittest.TestCase):
    def run_wf(self, fake, wf=WF, messages=None, store=None):
        return workflow.run(wf, next(iter(wf)), jwt(["contoso-assistant"]), messages, fake, store=store)

    def test_steps_run_as_the_user_and_the_answer_lists_each(self):
        f = Fake()
        text, r = self.run_wf(f)
        self.assertEqual([c[1] for c in f.mcp_calls], ["get_team_absences"])
        self.assertEqual(f.asked, [("contoso-assistant", "Summarise: ABS-4 luis-report")])
        self.assertIn("- absences (tool get_team_absences): done", text)
        self.assertIn("- found (if): then", text)
        self.assertIn("- summary (agent contoso-assistant): done", text)
        self.assertTrue(text.endswith("agent: Summarise: ABS-4 luis-report"))

    def test_an_agent_step_starts_from_what_the_steps_before_it_read(self):
        catalog = workflow.load_workflows(HERE / "workflows/catalog.json")
        f = Fake()
        workflow.run(catalog, "workflow-team-absences", jwt(["contoso-assistant"]), None, f)
        self.assertEqual((len(f.asked), f.agent_reads), (1, ["confidential", "private"]))
        ids = lambda steps: {x for st in steps for x in (ids(st["then"] + st.get("else", [])) if "if" in st else
                                                         {st["id"]} if "approval" not in st else ())}
        for name, wf in catalog.items():  # every tool or agent step says what it reads
            self.assertEqual(set(wf["reads"]), ids(wf["steps"]), name)
        f = Fake()  # control: nothing read before the agent step
        self.run_wf(f, {"workflow-team": {**WF["workflow-team"], "reads": {"summary": ["private"]}}})
        self.assertIsNone(f.agent_reads)

    def test_if_takes_the_else_branch_when_the_result_lacks_the_text(self):
        f = Fake(rows="nothing")
        text, _ = self.run_wf(f)
        self.assertIn("- found (if): else", text)
        self.assertEqual(f.asked, [("contoso-assistant", "Say nothing to report.")])

    def test_a_tool_the_user_is_not_offered_fails_the_run(self):
        f = Fake(listed=())
        text, _ = self.run_wf(f)
        self.assertEqual(f.mcp_calls, [])
        self.assertIn("- absences (tool get_team_absences): failed", text)
        self.assertIn("- found (if): skipped", text)
        self.assertIn("Workflow team: failed", text)
        self.assertTrue(text.endswith("Not available to you"))

    def test_an_agent_that_refuses_the_user_fails_the_step(self):
        text, _ = self.run_wf(Fake(agent_code=403))
        self.assertIn("- summary (agent contoso-assistant): failed", text)
        self.assertTrue(text.endswith("Not available to you"))

    def test_a_user_without_the_role_is_forbidden_and_runs_nothing(self):
        f = Fake(roles=("employee",))
        with self.assertRaises(agent.Forbidden):
            self.run_wf(f)
        self.assertEqual(f.mcp_calls, [])

    def test_a_token_not_issued_for_the_runner_is_refused(self):
        with self.assertRaises(agent.Refused):
            workflow.run(WF, "workflow-team", jwt(["lab-gateway"]), None, Fake())

    def test_the_run_stops_after_max_steps(self):
        wf = {"workflow-team": {**WF["workflow-team"], "maxSteps": 1}}
        f = Fake()
        text, _ = self.run_wf(f, wf)
        self.assertEqual(f.asked, [])
        self.assertTrue(text.endswith("Stopped: this run reached its limit of 1 steps."))


class Approval(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = workflow.Store(self.dir.name)
        self.fake = Fake(roles=("employee",), listed=("book_absence",))

    def park(self):
        text, _ = workflow.run(LEAVE, "workflow-leave", jwt(["contoso-assistant"]), ASK, self.fake, store=self.store)
        return text, next(iter(self.store.runs))

    def who(self, roles, sub, name):
        return {"sub": sub, "name": name, "groups": roles, "token": token(roles, sub, name)}

    def decide(self, tool, who, rid, store=None):
        return workflow.decide(LEAVE, store or self.store, who, tool, {"id": rid}, self.fake)

    def test_the_run_parks_and_nothing_is_booked(self):
        text, rid = self.park()
        self.assertIn(f"Waiting for approval (run {rid})", text)
        self.assertIn("Leave for marta from 2027-01-11 to 2027-01-15", text)
        self.assertEqual(self.fake.mcp_calls, [])
        self.assertFalse(any("client_credentials" in f for f in self.fake.forms))

    def test_a_manager_approves_and_the_booking_runs_as_the_approver(self):
        _, rid = self.park()
        luis = self.who(["manager"], "s-luis", "luis")
        self.fake.roles, self.fake.sub, self.fake.name = ("manager",), "s-luis", "luis"  # what Keycloak's exchange answers for him
        text, err = self.decide("approve", luis, rid)
        self.assertFalse(err)
        self.assertEqual(self.fake.mcp_calls, [(token(["manager"], "s-luis", "luis"), "book_absence", {
            "employee": "marta", "start": "2027-01-11", "end": "2027-01-15", "requester": "marta", "approver": "luis"})])
        self.assertIn("subject_token=" + luis["token"], self.fake.forms[-1])  # his approve call's token, exchanged
        self.assertFalse(any("client_credentials" in f for f in self.fake.forms))
        self.assertIn("- book (tool book_absence): done", text)
        self.assertEqual(self.store.runs[rid]["status"], "done")
        self.assertNotIn(luis["token"], json.dumps(self.store.runs))  # no token is kept

    def test_a_refused_exchange_leaves_the_run_waiting(self):
        _, rid = self.park()
        self.fake.exchange_code = 400
        self.assertTrue(self.decide("approve", self.who(["manager"], "s-luis", "luis"), rid)[1])
        self.assertEqual((self.fake.mcp_calls, self.store.runs[rid]["status"]), ([], "waiting"))

    def test_nobody_decides_on_their_own_request_or_without_the_role(self):
        _, rid = self.park()
        for who in (self.who(["manager"], "s-marta", "marta"), self.who(["employee"], "s-ana", "ana")):
            for tool in ("approve", "reject"):
                self.assertTrue(self.decide(tool, who, rid)[1], (who, tool))
        self.assertEqual((self.fake.mcp_calls, self.store.runs[rid]["status"]), ([], "waiting"))

    def test_pending_approvals_are_those_for_my_role_and_not_mine(self):
        _, rid = self.park()
        listing = lambda who: json.loads(workflow.decide(LEAVE, self.store, who, "list_pending_approvals", {}, self.fake)[0])
        self.assertEqual([r["id"] for r in listing(self.who(["manager"], "s-luis", "luis"))], [rid])
        self.assertEqual(listing(self.who(["employee"], "s-ana", "ana")), [])
        self.assertEqual(listing(self.who(["manager"], "s-marta", "marta")), [])

    def test_reject_ends_the_run(self):
        _, rid = self.park()
        self.assertFalse(self.decide("reject", self.who(["manager"], "s-luis", "luis"), rid)[1])
        self.assertTrue(self.decide("approve", self.who(["manager"], "s-luis", "luis"), rid)[1])
        self.assertEqual((self.fake.mcp_calls, self.store.runs[rid]["status"]), ([], "rejected"))

    def test_a_parked_run_survives_a_restart(self):
        _, rid = self.park()
        again = workflow.Store(self.dir.name)  # a new pod reading the claim
        self.assertFalse(self.decide("approve", self.who(["manager"], "s-luis", "luis"), rid, again)[1])
        self.assertEqual(again.runs[rid]["status"], "done")

    def test_a_request_without_dates_fails_before_it_waits(self):
        text, _ = workflow.run(LEAVE, "workflow-leave", jwt(["contoso-assistant"]), [{"role": "user", "content": "leave please"}],
                               self.fake, store=self.store)
        self.assertIn("- approval (approval): failed", text)
        self.assertIn(workflow.NEEDS_DATES, text)
        self.assertEqual([r["status"] for r in self.store.runs.values()], ["failed"])  # kept, but nobody can decide on it

    def request(self, args, who=None):
        wf = {"workflow-leave": {**LEAVE["workflow-leave"], "tool": {"name": "request_leave", "about": "Asks for leave", "params": [
            {"name": "start", "about": "First day"}, {"name": "end", "about": "Last day"}]}}}
        msg = {"id": 1, "method": "tools/call", "params": {"name": "request_leave", "arguments": args}}
        r = workflow.mcp_reply(wf, self.store, who or self.who(["employee"], "s-marta", "marta"), msg, self.fake)["result"]
        return wf, r["content"][0]["text"], r["isError"]

    def test_a_tool_call_parks_the_callers_own_request_and_the_approval_books_it(self):
        dates = {"start": "2099-01-05", "end": "2099-01-09"}
        wf, text, err = self.request(dates)
        rid = next(iter(self.store.runs))
        self.assertEqual((err, self.fake.mcp_calls, self.fake.forms), (False, [], []))
        self.assertIn(f"Waiting for approval (run {rid}): Leave for marta from 2099-01-05 to 2099-01-09.", text)
        self.assertIn(rid, self.request(dates)[1])  # asked twice: the same request
        self.assertEqual(len(self.store.runs), 1)
        self.fake.roles, self.fake.sub, self.fake.name = ("manager",), "s-luis", "luis"
        workflow.decide(wf, self.store, self.who(["manager"], "s-luis", "luis"), "approve", {"id": rid}, self.fake)
        self.assertEqual(self.fake.mcp_calls[0][2], {"employee": "marta", **dates, "requester": "marta", "approver": "luis"})
        self.assertNotIn(rid, self.request(dates)[1])  # decided: a new one
        self.assertEqual(len(self.store.runs), 2)

    def test_a_tool_call_naming_someone_else_or_with_bad_dates_starts_nothing(self):
        good = {"start": "2099-01-05", "end": "2099-01-09"}
        for args, why in (({**good, "employee": "jordi"}, "for the person asking"), ({**good, "requester": "jordi"}, "for the person asking"),
                          ({"start": "2099-01-05"}, "for the person asking"), (["x"], "for the person asking"), ({**good, "end": 5}, "for the person asking"),
                          ({**good, "start": "2099-02-30"}, "real day"), ({**good, "start": "5 January"}, "real day"),
                          ({"start": "2099-01-09", "end": "2099-01-05"}, "end is before start"),
                          ({"start": "2020-01-01", "end": "2099-01-05"}, "in the past: today is")):
            _, text, err = self.request(args)
            self.assertTrue(err and why in text, (args, text))
        for who in (self.who(["finance"], "s-x", "x"), self.who(["employee"], "", "nobody")):
            self.assertEqual(self.request(good, who)[1:], (workflow.NOT_AVAILABLE, True))
        self.assertEqual(self.store.runs, {})

    def test_one_person_has_at_most_ten_requests_waiting(self):
        ask = lambda n, who=None: self.request({"start": "2099-01-05", "end": f"2099-02-{n:02}"}, who)[1:]
        self.assertFalse(any(ask(n)[1] for n in range(1, workflow.MAX_WAITING + 1)))
        text, err = ask(28)
        self.assertTrue(err and "wait for approval already" in text)
        self.assertFalse(ask(1)[1])  # the same request again is no new one
        self.assertFalse(ask(28, self.who(["employee"], "s-ana", "ana"))[1])

    def test_the_tool_is_listed_with_todays_date(self):
        wf = self.request({})[0]
        tool = workflow.mcp_reply(wf, self.store, {}, {"id": 1, "method": "tools/list"})["result"]["tools"][-1]
        self.assertRegex(tool["description"], r"^Asks for leave\. Today is \w+day \d{4}-\d\d-\d\d\.$")
        self.assertEqual((tool["inputSchema"]["required"], tool["inputSchema"]["additionalProperties"]), (["start", "end"], False))

    def test_the_mcp_server_takes_only_live_tokens_issued_for_it(self):
        who = workflow.introspect(token(["manager"], "s-luis", "luis"), self.fake)
        self.assertEqual((who["name"], who["groups"]), ("luis", ["manager"]))
        self.fake.active = False
        self.assertIsNone(workflow.introspect(token(["manager"]), self.fake))
        self.fake.active = True
        self.assertIsNone(workflow.introspect(jwt(["lab-gateway"]), self.fake))


    def say(self, who, text, before=""):
        return workflow.approvals(LEAVE, self.store, who, [*([{"role": "assistant", "content": before}] if before else []),
                                                           {"role": "user", "content": text}], self.fake)

    def test_in_chat_a_manager_sees_the_request_and_the_button_decides_it_as_them(self):
        _, rid = self.park()
        luis = self.who(["manager"], "s-luis", "luis")
        self.fake.roles, self.fake.sub, self.fake.name = ("manager",), "s-luis", "luis"
        shown, buttons = self.say(luis, "hi")
        self.assertIn(f"`Leave for marta from 2027-01-11 to 2027-01-15` · asked by `marta` · run `{rid}`", shown)
        self.assertEqual(buttons, [f"Approve {rid} · marta, leave", f"Reject {rid} · marta, leave"])
        text, buttons = self.say(luis, buttons[0], shown)
        self.assertIn("- book (tool book_absence): done", text)
        self.assertEqual((buttons, len(self.fake.mcp_calls), self.store.runs[rid]["status"]), ([], 1, "done"))
        for who in (luis, self.who(["employee"], "s-marta", "marta")):
            self.assertRegex(self.say(who, "hi")[0], r"leave\*\* · done · `Leave for marta .*` · asked by `marta` · approved by `luis`")
        self.assertNotIn("asked by", self.say(self.who(["manager"], "s-other", "other"), "hi")[0])
        self.say(luis, f"Approve {rid}", shown)  # sent again: nothing more happens
        self.assertEqual(len(self.fake.mcp_calls), 1)

    def test_in_chat_nothing_is_decided_on_a_run_not_shown_or_in_other_words_or_by_the_wrong_person(self):
        _, rid = self.park()
        luis, marta, ana = self.who(["manager"], "s-luis", "luis"), self.who(["manager"], "s-marta", "marta"), self.who(["employee"], "s-ana", "ana")
        shown = self.say(luis, "hi")[0]
        for who, text, before in ((luis, f"approve {rid}", ""), (luis, f"please approve {rid}", shown), (luis, "approve", shown),
                                  (marta, f"approve {rid}", shown), (ana, f"approve {rid}", shown)):
            self.say(who, text, before)
            self.assertEqual((self.fake.mcp_calls, self.store.runs[rid]["status"]), ([], "waiting"), (who["name"], text))
        for who in (marta, ana):
            self.assertIn("Waiting for you (0)", self.say(who, "hi")[0])

    def test_in_chat_a_requesters_text_is_shown_as_typed(self):
        _, rid = self.park()
        self.store.runs[rid]["text"] = "x\n![a](https://evil.test) (1 day % 30 $ñ) `12345678`"
        shown = self.say(self.who(["manager"], "s-luis", "luis"), "hi")[0]
        self.assertIn("· `x ![a](https://evil.test) (1 day % 30 $ñ) '12345678'` ·", shown)

    def test_the_chat_sends_the_buttons_as_an_event_of_the_stream(self):
        _, rid = self.park()
        class H(workflow.Handler):
            def __init__(self): self.sent = b""
            def send_response(self, *a): pass
            send_header = send_response
            def end_headers(self): pass
            def chunk(self, data): self.sent += data
        h = H()
        self.fake.roles, self.fake.sub, self.fake.name = ("manager",), "s-luis", "luis"
        h.workflows, h.store, h.post, h.path = LEAVE, self.store, self.fake, "/v1/chat/completions"
        h.body = lambda: (token(["manager"]), {"model": workflow.APPROVALS, "stream": True, "messages": [{"role": "user", "content": "hi"}]})
        h.do_POST()
        last = [json.loads(line[6:]) for line in h.sent.decode().splitlines() if line.startswith("data: {")][-1]
        self.assertEqual(last["event"], {"type": "chat:message:follow_ups", "data": {"follow_ups": [f"Approve {rid} · marta, leave", f"Reject {rid} · marta, leave"]}})
        self.assertIn(rid, last["choices"][0]["delta"]["content"])


class History(unittest.TestCase):
    def setUp(self):
        self.store = workflow.Store("")
        self.fake = Fake(roles=("employee", "manager"), listed=("get_team_absences", "book_absence"))

    def run_as(self, wf, sub, name):
        claims = {"sub": sub, "preferred_username": name, "groups": ["employee", "manager"]}
        return workflow.run_started(wf, next(iter(wf)), next(iter(wf.values())), "t", claims, ASK, self.fake, self.store, None)

    def mine(self, sub):
        text, _ = workflow.decide(WF, self.store, {"sub": sub, "name": sub, "groups": ["employee"]}, "my_runs", {}, self.fake)
        return json.loads(text)

    def test_every_run_is_kept_with_its_steps_and_only_the_requester_sees_it_without_results(self):
        self.run_as(WF, "s-marta", "marta")
        [row] = self.mine("s-marta")
        self.assertEqual((row["workflow"], row["status"]), ("team", "done"))
        self.assertEqual([(s["id"], s["status"]) for s in row["steps"]], [("absences", "done"), ("found", "then"), ("summary", "done")])
        self.assertNotIn("ABS-4", json.dumps(row))  # an agent reads this: a result can hold what outsiders wrote
        [full] = workflow.history(WF, self.store)
        self.assertIn("ABS-4", full["steps"][0]["result"])
        self.assertEqual((full["trigger"], full["requester"]), ("chat", "marta"))
        self.assertEqual(self.mine("s-ana"), [])
        self.assertEqual(workflow.history(WF, self.store, ""), [])  # a caller without a sub sees nothing
        self.assertEqual([r["id"] for r in workflow.history(WF, self.store)], [row["id"]])  # the portal's view: all

    def test_a_requester_reads_what_they_asked_and_who_decided_when(self):
        luis = {"sub": "s-luis", "name": "luis", "groups": ["manager"], "token": token(["manager"], "s-luis", "luis")}
        for tool, status in (("approve", "done"), ("reject", "rejected")):
            self.store.runs.clear()
            self.run_as(LEAVE, "s-marta", "marta")
            [row] = self.mine("s-marta")
            self.assertEqual((row["status"], row["request"]), ("waiting", "Leave for marta from 2027-01-11 to 2027-01-15"))
            self.assertNotIn("approver", row)
            workflow.decide(LEAVE, self.store, luis, tool, {"id": row["id"]}, self.fake)
            [row] = self.mine("s-marta")
            self.assertEqual((row["status"], row["approver"]), (status, "luis"))
            self.assertRegex(row["decided"], r"^\d{4}-\d\d-\d\d \d\d:\d\d UTC$")
            self.assertEqual(self.mine("s-luis"), [])  # who decided isn't who asked
        self.store.runs[row["id"]].update(status="waiting")  # an approval that could not go on
        self.assertNotIn("approver", self.mine("s-marta")[0])
        self.store.runs[row["id"]].update(trigger="tool")
        self.assertNotIn("request", self.mine("s-marta")[0])  # an agent wrote its {{input}}
        self.store.runs[row["id"]].update(trigger="chat")
        self.store.runs[row["id"]]["steps"].insert(0, ["read", "tool searchJira", "done"])
        self.assertNotIn("request", self.mine("s-marta")[0])  # its text may quote what a step read

    def test_runs_older_than_thirty_days_are_deleted(self):
        self.run_as(WF, "s-marta", "marta")
        [rid] = self.store.runs
        self.store.runs[rid]["created"] -= workflow.RETENTION + 1
        self.assertEqual(workflow.history(WF, self.store), [])
        self.assertEqual(self.store.runs, {})

    def test_the_claim_holds_nothing_older_than_thirty_days(self):
        with tempfile.TemporaryDirectory() as d:
            store = workflow.Store(d)
            store.put({"id": "old", "created": int(workflow.time.time()), "status": "done"})
            store.runs["old"]["created"] = 1
            self.assertTrue(store.purge())
            self.assertEqual(workflow.Store(d).runs, {})


DIGEST = {"workflow-digest": {"name": "digest", "maxSteps": 2, "schedule": "0 2 * * *", "steps": [
    {"id": "updated", "tool": "searchJira", "args": {"jql": "updated >= -1d"}},
    {"id": "banded", "tool": "get_salary_bands"}]}}
DIGEST_TOKEN = token(["workflow-runner"], "s-wf", "service-account-workflows")


class Scheduled(unittest.TestCase):
    def setUp(self):
        self.store = workflow.Store("")
        self.fake = Fake(roles=(), listed=("searchJira",), rows="ISSUE-1 changed")
        self.fake.wf_token = DIGEST_TOKEN

    def test_cron_matches_the_minute_in_utc(self):
        at = lambda *t: workflow.time.gmtime(calendar.timegm(t + (0, 0, 0)))  # Y M D h m s
        mon = (2027, 1, 4, 2, 0, 0)  # a Monday
        for expr, when, due in (("0 2 * * *", mon, True), ("1 2 * * *", mon, False), ("*/15 * * * *", (2027, 1, 4, 2, 45, 0), True),
                                ("* * * * 1", mon, True), ("* * * * 0", mon, False), ("0 2 4 1 *", mon, True),
                                ("0 1-3 * * 1,3", mon, True), ("0 2 * * 7", (2027, 1, 3, 2, 0, 0), True),
                                ("0 2 5 * 1", mon, True)):  # both day fields given: either matches
            self.assertEqual(workflow.cron_due(expr, at(*when)), due, (expr, when))

    def test_a_timer_run_is_made_as_the_runners_own_client_and_recorded_with_its_sub(self):
        wfs = {"workflow-digest": {**DIGEST["workflow-digest"], "steps": DIGEST["workflow-digest"]["steps"][:1]}}
        [rid] = workflow.run_due(wfs, self.store, only_due=False, post=self.fake)
        self.assertEqual(self.fake.mcp_calls, [(DIGEST_TOKEN, "searchJira", {"jql": "updated >= -1d"})])
        [row] = workflow.history(wfs, self.store)
        self.assertEqual((row["id"], row["trigger"], row["status"], row["requester"]), (rid, "schedule", "done", "service-account-workflows"))
        self.assertEqual(row["steps"], [{"id": "updated", "kind": "tool searchJira", "status": "done", "result": "ISSUE-1 changed"}])
        self.assertEqual(self.store.runs[rid]["requester"]["sub"], "s-wf")
        self.assertFalse(any("grant_type=urn" in f for f in self.fake.forms))  # no user token was exchanged
        self.assertTrue(any("grant_type=client_credentials" in f and "client_id=" + workflow.agent.CLIENT_ID in f for f in self.fake.forms))

    def test_a_tool_outside_the_workflows_role_is_not_available_and_fails_the_run(self):
        workflow.run_due(DIGEST, self.store, only_due=False, post=self.fake)
        [row] = workflow.history(DIGEST, self.store)
        self.assertEqual(row["status"], "failed")
        self.assertEqual([(s["id"], s["status"]) for s in row["steps"]], [("updated", "done"), ("banded", "failed")])
        self.assertEqual(row["steps"][1]["result"], workflow.NOT_AVAILABLE)
        self.assertEqual([c[1] for c in self.fake.mcp_calls], ["searchJira"])

    def test_only_due_workflows_start_and_a_refused_token_is_a_recorded_failure(self):
        self.assertEqual(workflow.run_due(DIGEST, self.store, now=calendar.timegm((2027, 1, 4, 3, 0, 0)), post=self.fake), [])
        self.fake.wf_token = ""
        workflow.run_due(DIGEST, self.store, only_due=False, post=self.fake)
        [row] = workflow.history(DIGEST, self.store)
        self.assertEqual((row["status"], row["trigger"]), ("failed", "schedule"))

    def test_a_scheduled_workflow_is_no_chat_model(self):
        class H(workflow.Handler):
            def __init__(self): pass
        h = H()
        h.workflows, sent = DIGEST, []
        h.headers = {"Authorization": "Bearer t", "Content-Length": "2"}
        h.rfile = type("R", (), {"read": lambda self, n: b"{}"})()
        h.path = "/v1/chat/completions"
        h.error = lambda code, msg: sent.append(code)
        h.body = lambda: ("t", {"model": "workflow-digest"})
        h.do_POST()
        self.assertEqual(sent, [400])


TRIAGE = {"workflow-triage": {"name": "triage", "maxSteps": 1, "webhook": "jira", "steps": [
    {"id": "issue", "tool": "getJiraIssue", "args": {"issueIdOrKey": "{{issue}}"}}]}}
EVENT = json.dumps({"webhookEvent": "jira:issue_created", "issue": {"key": "CI-7"}}).encode()


class Webhook(unittest.TestCase):
    """Hooks.do_POST: the signature, the replay check and the run, with the fake Keycloak and gateway."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        os.makedirs(f"{self.dir.name}/triage")
        pathlib.Path(self.dir.name, "triage", "secret").write_bytes(b"s3cret")
        workflow.HOOK_DIR = self.dir.name
        self.fake = Fake(roles=(), listed=("getJiraIssue",), rows="CI-7: printer is on fire")
        self.fake.wf_token = DIGEST_TOKEN
        self.store, self.started = workflow.Store(""), []

    def tearDown(self):
        self.dir.cleanup()

    def test_a_refused_requests_body_never_reaches_the_next_request(self):
        for handler, path in ((workflow.Hooks, "/hooks/none"), (workflow.History, "/runs"), (workflow.Handler, "/v1/chat/completions"),
                              (workflow.agent.Handler, "/v1/chat/completions"), (workflow.agent.Handler, "/healthz")):
            quiet = type("Quiet", (handler,), {"log_message": lambda *a: None})
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), quiet)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            inner = b"GET /inner HTTP/1.1\r\nHost: x\r\n\r\n"
            for method in (b"POST", b"GET"):
                with self.subTest(handler=handler.__qualname__, path=path, method=method), \
                        socket.create_connection(srv.server_address, timeout=5) as c:
                    c.sendall(b"%s %s HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n%s" % (method, path.encode(), len(inner), inner))
                    got = b"".join(iter(lambda: c.recv(65536), b""))  # until the server closes: a timeout fails the test
                    self.assertEqual(got.count(b"HTTP/1.1 "), 1, got)
                    self.assertIn(b"Connection: close", got)

    def post(self, body=EVENT, path="/hooks/triage", sig="", delivery="d-1"):
        sig = sig or "sha256=" + workflow.hmac.new(b"s3cret", body, workflow.hashlib.sha256).hexdigest()
        sent = []

        class H(workflow.Hooks):
            def __init__(self): pass
        h = H()
        h.workflows, h.store, h.post, h.path = TRIAGE, self.store, self.fake, path
        h.headers = {"Content-Length": str(len(body)), workflow.SIGNATURE: sig, workflow.DELIVERY: delivery}
        h.rfile = type("R", (), {"read": lambda self, n: body})()
        h.start = lambda fn: (self.started.append(1), fn())  # the run, at once
        h.send = lambda code, data, *a, **k: sent.append((code, data))
        h.error = lambda code, msg: sent.append((code, msg))
        h.do_POST()
        return sent[0]

    def test_a_signed_issue_created_event_runs_the_workflow_as_the_runner_and_answers_202(self):
        code, data = self.post()
        self.assertEqual((code, data["status"]), (202, "accepted"))
        self.assertEqual(self.fake.mcp_calls, [(DIGEST_TOKEN, "getJiraIssue", {"issueIdOrKey": "CI-7"})])
        [row] = workflow.history(TRIAGE, self.store)
        self.assertEqual((row["id"], row["trigger"], row["status"], row["requester"]),
                         (data["id"], "webhook", "done", "service-account-workflows"))
        self.assertEqual(row["steps"][0]["result"], "CI-7: printer is on fire")

    def test_no_signature_a_wrong_one_or_a_changed_body_is_401_and_starts_nothing(self):
        good = "sha256=" + workflow.hmac.new(b"s3cret", EVENT, workflow.hashlib.sha256).hexdigest()
        changed = EVENT.replace(b"CI-7", b"CI-8")
        for body, sig in ((EVENT, "x"), (EVENT, "sha256=" + "0" * 64), (changed, good), (EVENT, good.replace("sha256=", "sha1="))):
            self.assertEqual(self.post(body, sig=sig)[0], 401, sig)
        pathlib.Path(self.dir.name, "triage", "secret").write_bytes(b"")  # no key made yet: nothing is signed right
        self.assertEqual(self.post()[0], 401)
        self.assertEqual((self.started, self.fake.mcp_calls, self.store.runs), ([], [], {}))

    def test_a_redelivery_with_the_same_identifier_runs_once(self):
        self.assertEqual(self.post()[1]["status"], "accepted")
        self.assertEqual(self.post()[1]["status"], "duplicate")
        self.assertEqual(self.post(delivery="d-2")[1]["status"], "duplicate")  # same issue key, new identifier
        self.assertEqual(len(self.started), 1)

    def test_only_webhook_workflows_have_a_path_and_other_events_start_nothing(self):
        self.assertEqual(self.post(path="/hooks/other")[0], 404)
        self.assertEqual(self.post(path="/v1/chat/completions")[0], 404)
        other = json.dumps({"webhookEvent": "jira:issue_updated", "issue": {"key": "CI-7"}}).encode()
        self.assertEqual(self.post(other)[1]["status"], "ignored")
        bad = json.dumps({"webhookEvent": "jira:issue_created", "issue": {"key": "x; drop"}}).encode()
        self.assertEqual(self.post(bad)[0], 400)
        self.assertEqual(self.started, [])

    def test_a_webhook_workflow_is_no_chat_model(self):
        self.assertTrue(workflow.runs_as_runner(TRIAGE["workflow-triage"]))


if __name__ == "__main__":
    unittest.main()
