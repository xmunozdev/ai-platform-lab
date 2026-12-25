"""A workflow file as the canvas's steps, and back: an edit rewrites only what changed in the YAML text, so untouched steps
and every comment stay as they are. Pure functions; changes.py checks the input and runs the catalog's validation.

A canvas step is {id, kind, target, text}, or {id, kind: "if", step, contains, then, else}; `was` is the id it had in the
file it was opened from. A checked step (changes.form_steps) also has `args`, and `data`: the step as in the YAML."""
import collections
import json
import re

import yaml

Item = collections.namedtuple("Item", "node start end col")  # a step in the text: its lines, with the comments above it, and its dash's column


class Layout(ValueError):
    """The file is written in a way this module can't edit without losing something."""


def quoted(text):
    return json.dumps(text, ensure_ascii=False)


def arg_text(args):
    """A tool's args, `name=value` per line; a value that wouldn't survive that is a JSON string."""
    plain = lambda v: v == v.strip() and "\n" not in v and unquoted(v) == v
    return "\n".join(f"{k}={v if plain(v) else quoted(v)}" for k, v in args.items())


def unquoted(value):
    try:
        out = json.loads(value) if value.startswith('"') else value
    except ValueError:
        return value
    return out if isinstance(out, str) else value


def row(st):
    """The canvas step of a step as in the YAML."""
    base = {"id": st["id"], "was": st["id"]}
    if "if" in st:
        return {**base, "kind": "if", "step": st["if"]["step"], "contains": st["if"]["contains"],
                "then": [row(x) for x in st["then"]], "else": [row(x) for x in st.get("else", [])]}
    if "tool" in st:
        return {**base, "kind": "tool", "target": st["tool"], "text": arg_text(st.get("args", {}))}
    if "agent" in st:
        return {**base, "kind": "agent", "target": st["agent"], "text": st["ask"]}
    return {**base, "kind": "approval", "target": st["approval"]["role"], "text": st["approval"]["text"]}


def by_id(steps):
    """{id: step as in the YAML}, branches included."""
    out = {}
    for st in steps:
        out[st["id"]] = st
        out.update(by_id(st.get("then", []) + st.get("else", [])))
    return out


def data(st):
    """A checked step as in the YAML."""
    if st["kind"] == "tool":
        return {"id": st["id"], "tool": st["target"], **({"args": st["args"]} if st["args"] else {})}
    if st["kind"] == "agent":
        return {"id": st["id"], "agent": st["target"], "ask": st["text"]}
    if st["kind"] == "approval":
        return {"id": st["id"], "approval": {"role": st["target"], "text": st["text"]}}
    return {"id": st["id"], "if": {"step": st["step"], "contains": st["contains"]}, "then": [data(x) for x in st["then"]],
            **({"else": [data(x) for x in st["else"]]} if st["else"] else {})}


def flow_args(args):
    return "{" + ", ".join(f"{k}: {quoted(v)}" for k, v in args.items()) + "}"


def step_lines(steps):
    """The YAML lines of a list of steps, each a `- id: …` item indented by two."""
    out = []
    for st in steps:
        out.append(f"  - id: {st['id']}")
        if st["kind"] == "tool":
            out.append(f"    tool: {st['target']}")
            if st["args"]:
                out.append(f"    args: {flow_args(st['args'])}")
        elif st["kind"] == "agent":
            out += [f"    agent: {st['target']}", f"    ask: {quoted(st['text'])}"]
        elif st["kind"] == "approval":
            out += ["    approval:", f"      role: {st['target']}", f"      text: {quoted(st['text'])}"]
        else:
            out.append(f"    if: {{step: {st['step'] or quoted('')}, contains: {quoted(st['contains'])}}}")
            for branch in ("then", "else"):
                if st[branch]:
                    out += [f"    {branch}:", *("    " + line for line in step_lines(st[branch]))]
    return out


def comments(text):
    """[(position, comment)]: what stands between the YAML tokens."""
    out, end = [], 0
    for token in yaml.scan(text, Loader=yaml.SafeLoader):
        out += [(end + m.start(), m[0].rstrip()) for m in re.finditer(r"#.*", text[end:token.start_mark.index])]
        end = max(end, token.end_mark.index)
    return out


def fields(node):
    """{key: (key node, value node)} of a mapping node."""
    return {k.value: (k, v) for k, v in node.value} if isinstance(node, yaml.MappingNode) else {}


class Editor:
    def __init__(self, text):
        self.text = text if text.endswith("\n") else text + "\n"
        self.top = fields(yaml.compose(self.text, Loader=yaml.SafeLoader))
        self.items, self.used = {}, set()
        self.index(*self.top["steps"])

    def end(self, node):
        """Where a node's text ends, without the blank lines and comments after it."""
        if isinstance(node, yaml.ScalarNode):
            start = node.start_mark.index
            return start + len(self.text[start:node.end_mark.index].rstrip())
        if node.flow_style or not node.value:
            return node.end_mark.index
        last = node.value[-1]
        return self.end(last[1] if isinstance(last, tuple) else last)

    def next_line(self, at):
        return self.text.index("\n", at) + 1

    def region(self, key, seq):
        """The lines of a block list's items, comments above the first included."""
        return self.next_line(key.end_mark.index), self.next_line(self.end(seq))

    def index(self, key, seq):
        """Finds every step of a block list, and those of its branches."""
        if seq.flow_style:
            return
        start = self.region(key, seq)[0]
        for node in seq.value:
            end = self.next_line(self.end(node))
            f = fields(node)
            self.items[f["id"][1].value] = Item(node, start, end, seq.start_mark.column)
            for branch in ("then", "else"):
                if branch in f:
                    self.index(*f[branch])
            start = end

    def splice(self, start, end, edits):
        """text[start:end] with [(start, end, new text)] applied."""
        out = self.text[start:end]
        for a, b, new in sorted(edits, reverse=True):
            out = out[:a - start] + new + out[b - start:]
        return out

    def scalar(self, node, value):
        return node.start_mark.index, self.end(node), value

    def steps(self, steps, col):
        """The lines of a list of checked steps whose dashes are at column `col`."""
        out = []
        for st in steps:
            item = self.items.get(st.get("was"))
            if not item:
                out += [" " * col + line[2:] + "\n" for line in step_lines([st])]
                continue
            self.used.add(st["was"])
            for line in self.step(item, st).splitlines(keepends=True):
                gap = len(line) - len(line.lstrip(" "))
                out.append(" " * max(0, gap + col - item.col) + line[gap:] if line.strip() else line)
        return "".join(out)

    def step(self, item, st):
        """A step's lines with only its changed values rewritten."""
        f, old, edits = fields(item.node), st["data"], []
        keys_at = " " * item.node.start_mark.column
        if st["id"] != old["id"]:
            edits.append(self.scalar(f["id"][1], st["id"]))
        if st["kind"] == "tool" and st["args"] != old.get("args", {}):
            if "args" not in f or not st["args"] or item.node.flow_style:
                return self.again(item, st, edits, f)
            key, value = f["args"]
            if set(st["args"]) == set(old["args"]):
                have = fields(value)
                edits += [self.scalar(have[k][1], quoted(v)) for k, v in st["args"].items() if v != old["args"][k]]
            else:
                edits.append((key.end_mark.index, self.end(value), f": {flow_args(st['args'])}"))
        if st["kind"] == "agent" and st["text"] != old["ask"]:
            edits.append(self.scalar(f["ask"][1], quoted(st["text"])))
        if st["kind"] == "approval" and st["text"] != old["approval"]["text"]:
            edits.append(self.scalar(fields(f["approval"][1])["text"][1], quoted(st["text"])))
        if st["kind"] == "if":
            cond = fields(f["if"][1])
            edits += [self.scalar(cond[k][1], new) for k, new in (("step", st["step"] or quoted("")), ("contains", quoted(st["contains"])))
                      if st[k] != old["if"][k]]
            for branch in ("then", "else"):
                if branch not in f:
                    if st[branch]:
                        at = self.region(*f["then"])[1]
                        edits.append((at, at, f"{keys_at}else:\n" + self.steps(st[branch], len(keys_at) + 2)))
                    continue
                key, seq = f[branch]
                if [data(x) for x in st[branch]] == old.get(branch):
                    self.used |= set(by_id(old[branch]))
                    continue
                if seq.flow_style:
                    raise Layout(f"step {st['id']}: its {branch} branch is on one line")
                a, b = self.region(key, seq)
                if st[branch]:
                    edits.append((a, b, self.steps(st[branch], seq.start_mark.column)))
                else:
                    edits.append((self.text.rindex("\n", 0, key.start_mark.index) + 1, b, ""))
        return self.splice(item.start, item.end, edits)

    def again(self, item, st, edits, f):
        """A tool step whose `args` line appears or goes."""
        if item.node.flow_style:
            edits.append((item.node.start_mark.index, self.end(item.node), "{" + ", ".join(
                f"{k}: {flow_args(v) if k == 'args' else v}" for k, v in data(st).items()) + "}"))
            edits = edits[-1:]
        elif st["args"]:
            edits.append((item.end, item.end, " " * item.node.start_mark.column + f"args: {flow_args(st['args'])}\n"))
        else:
            key, value = f["args"]
            edits.append((self.text.rindex("\n", 0, key.start_mark.index) + 1, self.next_line(self.end(value)), ""))
        return self.splice(item.start, item.end, edits)


def edit(text, steps, max_steps):
    """The file's text with these checked steps and limit; Layout if that would lose a comment or say something else."""
    old = yaml.safe_load(text)
    want = {**old, "maxSteps": max_steps, "steps": [data(st) for st in steps]}
    if want == old:
        return text
    e = Editor(text)
    key, seq = e.top["steps"]
    if seq.flow_style:
        raise Layout("its steps are on one line")
    edits = [] if max_steps == old["maxSteps"] else [e.scalar(e.top["maxSteps"][1], str(max_steps))]
    if want["steps"] != old["steps"]:
        edits.append((*e.region(key, seq), e.steps(steps, seq.start_mark.column)))
    new = e.splice(0, len(e.text), edits)
    gone = [i for sid, i in e.items.items() if want["steps"] != old["steps"] and sid not in e.used]
    lost = collections.Counter(c for at, c in comments(e.text) if not any(i.start <= at < i.end for i in gone))
    lost.subtract(c for _, c in comments(new))
    if yaml.safe_load(new) != want or any(n > 0 for n in lost.values()):
        raise Layout("a comment inside what changed would be lost")
    return new
