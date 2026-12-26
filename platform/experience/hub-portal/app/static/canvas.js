// The workflow canvas. A flow is a list of steps {id, kind, target, text} (`was`: the id in the file it was opened from); a condition (kind "if") has
// {step, contains, then, else} instead, two more lists. A place is {path, at}: path [] is the main flow,
// [i, "then"] a branch of its step i. Flow is pure (tested with Node); mount() draws it.
var Flow = (function () {
  var clone = function (x) { return JSON.parse(JSON.stringify(x)); };
  function list(flow, path) { return path.length ? flow[path[0]][path[1]] : flow; }

  // Every step in reading order with its place, branches after their condition.
  function all(flow) {
    var out = [];
    flow.forEach(function (st, i) {
      out.push({ step: st, place: { path: [], at: i } });
      if (st.kind === "if") ["then", "else"].forEach(function (b) {
        st[b].forEach(function (x, j) { out.push({ step: x, place: { path: [i, b], at: j } }); });
      });
    });
    return out;
  }

  // A new step from a catalog part, with a readable id no other step has.
  function make(flow, kind, target) {
    var base = kind === "approval" ? "approval" : kind === "if" ? "check" :
      target.replace(/([a-z0-9])([A-Z])/g, "$1_$2").replace(/-/g, "_").toLowerCase();
    var taken = all(flow).map(function (x) { return x.step.id; }), id = base;
    for (var n = 2; taken.indexOf(id) >= 0; n++) id = base + "_" + n;
    return kind === "if" ? { id: id, kind: kind, step: "", contains: "", then: [], else: [] } : { id: id, kind: kind, target: target, text: "" };
  }

  // Approvals and conditions only go in the main flow.
  function fits(kind, path) { return !path.length || (kind !== "approval" && kind !== "if"); }

  function insert(flow, place, step) {
    if (!fits(step.kind, place.path)) return flow;
    var out = clone(flow);
    list(out, place.path).splice(place.at, 0, clone(step));
    return out;
  }

  function remove(flow, place) {
    var out = clone(flow);
    list(out, place.path).splice(place.at, 1);
    return out;
  }

  // The step at `from`, moved to the slot `to` (a place counted before the move).
  function move(flow, from, to) {
    var step = list(flow, from.path)[from.at], path = to.path.slice(), at = to.at;
    if (!fits(step.kind, path)) return flow;
    if (String(from.path) === String(path) && from.at < at) at--;
    if (!from.path.length && path.length && from.at < path[0]) path[0]--;
    return insert(remove(flow, from), { path: path, at: at }, step);
  }

  // The ids whose result a step at `place` can use: tools and agents before it, not the other branch's.
  function earlier(flow, place) {
    var out = [];
    all(flow).some(function (x) {
      var p = x.place, same = String(p.path) === String(place.path);
      if (same && p.at >= place.at) return !place.path.length;
      if (place.path.length && !p.path.length && p.at >= place.path[0]) return p.at > place.path[0];
      if (place.path.length && p.path[0] === place.path[0] && !same) return false;
      if (x.step.kind === "tool" || x.step.kind === "agent") out.push(x.step.id);
      return false;
    });
    return out;
  }

  // The names a step at `place` can use: the start's (`uses`), the approver once an approval in the main flow came before, and earlier results.
  function values(flow, place, uses) {
    var before = place.path.length ? place.path[0] : place.at;
    var approved = flow.slice(0, before).some(function (st) { return st.kind === "approval"; });
    return uses.concat(approved ? ["approver"] : [], earlier(flow, place));
  }

  // A tool's text, `name=value` per line (a value that wouldn't survive that is a JSON string), as [[name, value]] and back.
  function unquoted(v) {
    try { var out = v[0] === '"' ? JSON.parse(v) : v; return typeof out === "string" ? out : v; } catch (e) { return v; }
  }
  function args(text) {
    return text.split("\n").filter(function (l) { return l.trim(); }).map(function (l) {
      var eq = l.indexOf("=");
      return eq < 0 ? [l.trim(), ""] : [l.slice(0, eq).trim(), unquoted(l.slice(eq + 1).trim())];
    });
  }
  function argText(pairs) {
    return pairs.filter(function (p) { return p[1].trim(); }).map(function (p) {
      var v = p[1];
      return p[0] + "=" + (v === v.trim() && v.indexOf("\n") < 0 && unquoted(v) === v ? v : JSON.stringify(v));
    }).join("\n");
  }
  // The text of a new tool step: a parameter whose example is a value offered here, or that has such a value's name, gets it.
  function filled(params, offered) {
    return argText(params.map(function (p) {
      var name = only(p.example) || p.name;
      return [p.name, offered.indexOf(name) >= 0 ? "{{" + name + "}}" : ""];
    }));
  }
  // The name in a text that is one {{name}} and nothing else, or "".
  function only(text) { return (/^\{\{\s*([\w-]+)\s*\}\}$/.exec(text) || [])[1] || ""; }

  return { values: values, args: args, argText: argText, filled: filled, only: only, all: all, make: make, fits: fits, insert: insert, remove: remove, move: move, earlier: earlier, list: list };
})();

if (typeof module !== "undefined") module.exports = Flow;
else document.addEventListener("DOMContentLoaded", function () {
  var root = document.getElementById("canvas");
  if (!root) return;
  var board = root.querySelector(".board"), said = root.querySelector("[role=status]"), unchecked = root.querySelector(".unchecked"), form = root.closest("form"), field = form.elements.steps;
  // Kept when the browser goes back from a refusal, but not once the file on main is another version.
  var version = root.dataset.version || "", back = history.state && history.state.version === version;
  var flow = back ? history.state.flow : JSON.parse(root.dataset.flow || "[]");
  var takes = JSON.parse(root.dataset.takes || "{}"), summary = root.querySelector(".summary pre");  // takes: {tool: its parameters}
  var trigger = function () { return root.dataset.trigger || form.elements.trigger.value; };
  var uses = function () { return (root.dataset.uses || (trigger() === "chat" ? "requester input start end" : "requester")).split(" "); };
  var here = null, moving = null, dragged = null, live = [];  // here: the chosen slot (none: the end)
  var LABEL = { tool: "Tool", agent: "Agent", approval: "Approval", if: "Condition" };
  var MEANS = { requester: "Person who asked: their username", input: "Their message: all they typed in chat", start: "Start date: the first date in their message",
    end: "End date: the second date in their message", approver: "Approver: username of who approved", issue: "Jira issue: the key of the new one" };
  var TEXT = { tool: "Arguments, name=value per line", agent: "Question to ask", approval: "Text to approve" };

  function h(tag, attrs) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] === true) el.setAttribute(k, "");
      else if (attrs[k] !== false) el.setAttribute(k, attrs[k]);
    });
    for (var i = 2; i < arguments.length; i++) el.append(arguments[i]);
    return el;
  }
  function say(text) { said.textContent = text; }
  function same(a, b) { return !!a && !!b && JSON.stringify(a) === JSON.stringify(b); }
  function save() {
    field.value = JSON.stringify(flow);
    live.forEach(function (f) { f(); });
    check();
  }
  // Each step's error, from the catalog's own validation: asked at every pause, the newest answer wins.
  var asked = 0, timer;
  function check() {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var mine = ++asked, boxes = board.querySelectorAll(".step-error");  // in reading order, like the answer
      if (!flow.length) { summary.textContent = "Nothing yet: add a part."; return; }
      fetch("/workflows/check", { method: "POST", redirect: "error", body: JSON.stringify({ trigger: trigger(), steps: flow }) })
        .then(function (r) { return r.json(); })
        .catch(function () { return { error: "no answer from the portal; reload the page" }; })
        .then(function (r) {
          if (mine !== asked) return;
          if (r.summary) summary.textContent = r.summary;
          unchecked.textContent = r.errors ? "" : "The steps can't be checked now: " + r.error + ".";
          boxes.forEach(function (box, i) {
            var text = (r.errors || [])[i] || "";
            if (box.textContent !== text) box.textContent = text;
          });
        });
    }, 400);
  }
  function set(next, text) { flow = next; moving = null; draw(); say(text); }

  function add(kind, target, place) {
    place = place || here || { path: [], at: flow.length };
    if (!Flow.fits(kind, place.path)) return say(LABEL[kind] + "s go in the main flow, not in a branch.");
    var step = Flow.make(flow, kind, target);
    if (kind === "tool" && takes[target]) step.text = Flow.filled(takes[target], Flow.values(flow, place, uses()));
    here = here && { path: place.path, at: place.at + 1 };
    set(Flow.insert(flow, place, step), "Added " + (target || "a condition") + ".");
    var card = document.getElementById("step-" + step.id);
    if (card) card.scrollIntoView({ block: "nearest" });
  }
  function put(from, to) {
    var kind = Flow.list(flow, from.path)[from.at].kind;
    if (!Flow.fits(kind, to.path)) return say(LABEL[kind] + "s go in the main flow, not in a branch.");
    here = null;
    set(Flow.move(flow, from, to), "Moved.");
  }

  function slot(path, at) {
    var place = { path: path, at: at }, el;
    var ok = function () { return dragged && Flow.fits(dragged.kind, path); };
    el = h("button", {
      type: "button", class: "slot", "aria-pressed": same(place, here) ? "true" : "false",
      "aria-label": (moving ? "Move here" : "Add here") + ": position " + (at + 1) + (path.length ? " of " + path[1] : ""),
      onclick: function () {
        if (moving) return put(moving, place);
        here = same(place, here) ? null : place;
        draw();
        say(here ? "The next part goes in the marked place." : "The next part goes at the end.");
      },
      ondragover: function (e) { if (ok()) { e.preventDefault(); el.classList.add("over"); } },
      ondragleave: function () { el.classList.remove("over"); },
      ondrop: function (e) {
        e.preventDefault();
        var d = dragged;
        if (!ok()) return;
        if (d.from) put(d.from, place); else add(d.kind, d.target, place);
      }
    }, moving ? "Move here" : "+");
    return el;
  }

  function dragging(el, what) {
    el.addEventListener("dragstart", function (e) {
      dragged = what;
      e.dataTransfer.setData("text/plain", what.target || what.kind);  // Firefox drags nothing without data
      setTimeout(function () { root.classList.add("dragging"); });  // Chrome drops a drag whose start moves the page
    });
    el.addEventListener("dragend", function () { dragged = null; root.classList.remove("dragging"); });
  }

  // A list of the values a step at `place` can use, kept up to date; `first` is its option for none of them.
  function picker(place, first, label) {
    var el = h("select", { class: "values", "aria-label": label });
    live.push(function () {
      var now = el.value;
      el.replaceChildren(h("option", { value: "" }, first));
      Flow.values(flow, place, uses()).forEach(function (x) { el.append(h("option", { value: x }, MEANS[x] || "Result of step " + x)); });
      el.value = now;
      if (el.selectedIndex < 0) el.value = "";
    });
    return el;
  }
  // Puts the picked value into a text box, at the cursor.
  function inserter(box, place, label) {
    var el = picker(place, "Insert a value\u2026", "Insert a value into " + label);
    el.addEventListener("change", function () {
      if (!el.value) return;
      box.setRangeText("{{" + el.value + "}}", box.selectionStart, box.selectionEnd, "end");
      el.value = "";
      box.dispatchEvent(new Event("input"));
      box.focus();
    });
    return el;
  }
  // One field per parameter: a value picked from the list, or typed.
  function fields(st, place) {
    var params = takes[st.target], have = Flow.args(st.text), box = h("div", { class: "params" });
    var known = params.map(function (p) { return p.name; });
    var pairs = params.map(function (p) { return [p.name, (have.find(function (a) { return a[0] === p.name; }) || ["", ""])[1]]; })
      .concat(have.filter(function (a) { return known.indexOf(a[0]) < 0; }));
    if (!pairs.length) box.append(h("p", {}, h("small", {}, "This tool needs nothing.")));
    pairs.forEach(function (pair, i) {
      var p = params[i] || { about: "Not a parameter of this tool: clear it", example: "", optional: true };
      var pick = picker(place, "Type it:", pair[0] + ": where the value comes from");
      var typed = h("input", { maxlength: "500", "aria-label": pair[0], placeholder: Flow.only(p.example) ? "" : p.example ? "e.g. " + p.example : "" });
      var set = function (v) { pair[1] = v; st.text = Flow.argText(pairs); save(); };
      typed.value = pair[1];
      pick.addEventListener("change", function () {
        typed.value = pick.value ? "{{" + pick.value + "}}" : "";
        set(typed.value);
        if (!pick.value) typed.focus();
      });
      typed.addEventListener("input", function () { set(typed.value); });
      live.push(function () {
        pick.value = Flow.only(pair[1]);
        if (pick.selectedIndex < 0) pick.value = "";
        // A name typed by hand stays in its box until the person leaves it.
        typed.hidden = !!pick.value && document.activeElement !== typed;
      });
      typed.addEventListener("blur", function () { typed.hidden = !!pick.value; });
      box.append(h("div", { class: "param" }, h("div", {}, h("b", {}, pair[0]), p.optional ? " (optional)" : h("span", { class: "required" }, " (required)"),
        h("small", {}, p.about)), h("div", {}, pick, typed)));
    });
    return box;
  }

  function card(st, place) {
    var input = function (key, label, el) {
      el.value = st[key];
      el.addEventListener("input", function () { st[key] = el.value; save(); });
      return h("label", {}, label, el);
    };
    var grip = h("span", { class: "grip", draggable: "true", title: "Drag to move", "aria-hidden": "true" }, "⠿");
    dragging(grip, { kind: st.kind, target: st.target, from: place });
    var head = h("div", { class: "step-head" }, grip, h("b", {}, LABEL[st.kind]), st.target ? h("code", {}, st.target) : "",
      h("button", { type: "button", "aria-pressed": same(place, moving) ? "true" : "false", onclick: function () {
        moving = same(place, moving) ? null : place;
        draw();
        say(moving ? "Pick the place to move it to." : "");
      } }, same(place, moving) ? "Cancel" : "Move"),
      h("button", { type: "button", "aria-label": "Delete " + st.id, onclick: function () {
        here = null;
        set(Flow.remove(flow, place), "Deleted " + st.id + ".");
      } }, "Delete"));
    var box = h("div", { class: "step " + st.kind, id: "step-" + st.id }, head, h("p", { class: "step-error", "aria-live": "polite" }));
    var id = input("id", "Step name, for later steps to refer to", h("input", { maxlength: "40", pattern: "[a-z][a-z0-9_]*", required: true }));
    if (st.kind === "if") {
      var pick = h("select", { required: true });
      pick.addEventListener("change", function () { st.step = pick.value; save(); });
      live.push(function () {
        pick.replaceChildren(h("option", { value: "" }, "pick a step"));
        Flow.earlier(flow, place).forEach(function (x) { pick.append(h("option", {}, x)); });
        pick.value = st.step;
        if (pick.selectedIndex < 0) pick.value = "";
      });
      box.append(h("div", { class: "grid" }, id, h("label", {}, "If the result of", pick),
        input("contains", "contains", h("input", { maxlength: "500", required: true }))));
      box.append(h("div", { class: "branches" }, branch(place.at, "then", st), branch(place.at, "else", st)));
      return box;
    }
    if (st.kind === "tool" && takes[st.target]) {
      box.append(fields(st, place), id);
      return box;
    }
    var text = h("textarea", { rows: "2", maxlength: "500", required: st.kind !== "tool" });
    box.append(input("text", TEXT[st.kind], text), inserter(text, place, TEXT[st.kind]), id);
    return box;
  }
  function branch(at, name, st) {
    return h("div", { class: "branch" }, h("b", {}, name === "then" ? "Then" : "Else (optional)"), steps(st[name], [at, name]));
  }
  function steps(items, path) {
    var box = h("div", { class: "lane" }, slot(path, 0));
    items.forEach(function (st, i) { box.append(card(st, { path: path, at: i }), slot(path, i + 1)); });
    return box;
  }
  function draw() {
    live = [];
    root.classList.remove("dragging");
    root.classList.toggle("moving", !!moving);
    board.replaceChildren(h("div", { class: "end" }, "Start"), steps(flow, []), h("div", { class: "end" }, "End"));
    save();
    history.replaceState({ flow: flow, version: version }, "");
  }

  root.querySelectorAll("[data-kind]").forEach(function (part) {
    var kind = part.dataset.kind, target = part.dataset.target || "";
    part.addEventListener("click", function () { add(kind, target); });
    dragging(part, { kind: kind, target: target });
  });
  var search = root.querySelector("[type=search]");
  search.addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });
  search.addEventListener("input", function (e) {
    var q = e.target.value.toLowerCase();
    root.querySelectorAll("[data-kind]").forEach(function (p) { p.hidden = p.textContent.toLowerCase().indexOf(q) < 0; });
  });
  form.addEventListener("change", function (e) { if (e.target.name === "trigger") save(); });
  form.addEventListener("submit", function (e) {
    if (!flow.length) { e.preventDefault(); say("Add at least one step."); said.scrollIntoView({ block: "center" }); }
    history.replaceState({ flow: flow, version: version }, "");
  });
  draw();
});
