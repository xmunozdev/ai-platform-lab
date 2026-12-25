// The workflow canvas's logic (app/static/canvas.js): what each drop, move and delete does to the flow.
const assert = require("node:assert"), test = require("node:test");
const Flow = require("./app/static/canvas.js");

const add = (flow, kind, target, path = [], at = flow.length) => Flow.insert(flow, { path, at }, Flow.make(flow, kind, target));
const ids = (steps) => steps.map((s) => (s.kind === "if" ? { [s.id]: [ids(s.then), ids(s.else)] } : s.id));
// read, check(then: a, b; else: c), last
function sample() {
  let f = add([], "tool", "read");
  f = add(f, "if", "");
  f = add(f, "tool", "a", [1, "then"], 0);
  f = add(f, "tool", "b", [1, "then"], 1);
  f = add(f, "agent", "c", [1, "else"], 0);
  return add(f, "tool", "last");
}

test("a part becomes a step with a readable id of its own", () => {
  let f = add([], "tool", "getJiraIssue");
  f = add(f, "tool", "getJiraIssue");
  f = add(f, "agent", "contoso-assistant");
  assert.deepEqual(ids(f), ["get_jira_issue", "get_jira_issue_2", "contoso_assistant"]);
});

test("parts go where they are dropped, branches included", () => {
  assert.deepEqual(ids(sample()), ["read", { check: [["a", "b"], ["c"]] }, "last"]);
  assert.deepEqual(ids(add(sample(), "approval", "hr", [], 0)), ["approval", "read", { check: [["a", "b"], ["c"]] }, "last"]);
});

test("approvals and conditions stay out of branches", () => {
  const f = sample();
  assert.equal(Flow.insert(f, { path: [1, "then"], at: 0 }, Flow.make(f, "approval", "hr")), f);
  assert.equal(Flow.move(f, { path: [], at: 1 }, { path: [1, "then"], at: 0 }), f);
});

test("a step moves within a list, into a branch and out of it", () => {
  const f = sample(), main = (at) => ({ path: [], at }), then = (at) => ({ path: [1, "then"], at });
  assert.deepEqual(ids(Flow.move(f, main(0), main(3))), [{ check: [["a", "b"], ["c"]] }, "last", "read"]);
  assert.deepEqual(ids(Flow.move(f, main(2), main(0))), ["last", "read", { check: [["a", "b"], ["c"]] }]);
  assert.deepEqual(ids(Flow.move(f, main(0), then(1))), [{ check: [["a", "read", "b"], ["c"]] }, "last"]);
  assert.deepEqual(ids(Flow.move(f, main(2), then(2))), ["read", { check: [["a", "b", "last"], ["c"]] }]);
  assert.deepEqual(ids(Flow.move(f, then(0), main(1))), ["read", "a", { check: [["b"], ["c"]] }, "last"]);
  assert.deepEqual(ids(Flow.move(f, then(0), then(2))), ["read", { check: [["b", "a"], ["c"]] }, "last"]);
  assert.deepEqual(ids(Flow.move(f, then(0), { path: [1, "else"], at: 1 })), ["read", { check: [["b"], ["c", "a"]] }, "last"]);
  assert.deepEqual(ids(Flow.move(f, main(1), main(2))), ids(f)); // the slot right after it: no change
  assert.deepEqual(ids(f), ids(sample())); // the flow given is never changed
});

test("deleting a condition deletes its branches", () => {
  assert.deepEqual(ids(Flow.remove(sample(), { path: [], at: 1 })), ["read", "last"]);
});

test("a step can use the results before it, not the other branch's or a later one's", () => {
  const f = sample(), at = (path, n) => Flow.earlier(f, { path, at: n });
  assert.deepEqual(at([], 0), []);
  assert.deepEqual(at([], 1), ["read"]);
  assert.deepEqual(at([1, "then"], 1), ["read", "a"]);
  assert.deepEqual(at([1, "else"], 0), ["read"]);
  assert.deepEqual(at([], 2), ["read", "a", "b", "c"]);
});
