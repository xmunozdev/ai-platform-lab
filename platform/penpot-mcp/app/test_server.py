"""Unit tests run at image build (Dockerfile): the three tools against a Penpot stand-in, no network."""

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anyio

TEAM, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
PROJECT, FOREIGN = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
LEAVE, SECRET = "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
ROOT, FRAME, TEXT = "00000000-0000-0000-0000-000000000000", "f0000000-0000-4000-8000-000000000001", "f0000000-0000-4000-8000-000000000002"
TOKEN = "fake-penpot-token-for-tests"


def leaf(text):
    return {"type": "root", "children": [{"type": "paragraph-set", "children": [
        {"type": "paragraph", "children": [{"text": text}]}]}]}


FILES = {
    LEAVE: {"id": LEAVE, "name": "Leave request", "projectId": PROJECT, "data": {
        "pages": ["p1"], "pagesIndex": {"p1": {"name": "Screens", "objects": {
            ROOT: {"id": ROOT, "type": "frame", "name": "Root Frame"},
            FRAME: {"id": FRAME, "type": "frame", "name": "Leave request", "frameId": ROOT},
            TEXT: {"id": TEXT, "type": "text", "name": "t", "frameId": FRAME, "content": leaf("Request leave")}}}},
        "components": {"k1": {"name": "Primary button", "path": "Buttons"}},
        "colors": {"c1": {"name": "Brand", "path": "", "color": "#0078d4", "opacity": 1}},
        "typographies": {"t1": {"name": "Title", "path": "", "fontFamily": "Inter", "fontSize": "24"}}}},
    SECRET: {"id": SECRET, "name": "Other team's design", "projectId": FOREIGN, "data": {}},
}
PROJECTS = {PROJECT: {"id": PROJECT, "name": "Contoso", "teamId": TEAM},
            FOREIGN: {"id": FOREIGN, "name": "Elsewhere", "teamId": OTHER}}


class Penpot(BaseHTTPRequestHandler):
    commands = []
    redirect = False

    def do_POST(self):
        command = self.path.rsplit("/", 1)[-1]
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        Penpot.commands.append(command)
        if Penpot.redirect:
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if self.headers.get("Authorization") != f"Token {TOKEN}":
            return self.reply(401, {"type": "authentication"})
        out = {
            "get-projects": lambda: [PROJECTS[PROJECT]] if body.get("teamId") == TEAM else [],
            "get-project": lambda: PROJECTS[body["id"]],
            "get-project-files": lambda: [{"id": f["id"], "name": f["name"]} for f in FILES.values()
                                          if f["projectId"] == body["projectId"]],
            "get-file": lambda: FILES[body["id"]],
            "get-file-tokens": lambda: {"color": {"brand": {"$value": "#0078d4", "$type": "color"}}},
        }.get(command)
        self.reply(404, {"type": "not-found"}) if out is None else self.reply(200, out())

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


httpd = ThreadingHTTPServer(("127.0.0.1", 0), Penpot)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
os.environ.update(PENPOT_URL=f"http://127.0.0.1:{httpd.server_port}", PENPOT_TEAM_ID=TEAM, PENPOT_TOKEN=TOKEN)

import server  # noqa: E402  (reads the environment above)


def call(fn, *args):
    return anyio.run(fn, *args)


class Tools(unittest.TestCase):
    def test_list_designs_names_the_team_files_as_untrusted(self):
        out = call(server.list_designs)
        self.assertEqual(out["source"], "untrusted design content")
        self.assertEqual([d["name"] for d in out["designs"]], ["Leave request"])

    def test_get_design_reads_pages_frames_and_texts(self):
        out = call(server.get_design, LEAVE)
        self.assertEqual(out["pages"][0]["name"], "Screens")
        self.assertEqual(out["pages"][0]["frames"], [{"name": "Leave request", "texts": ["Request leave"]}])
        self.assertEqual(out["components"][0]["name"], "Primary button")

    def test_get_design_tokens_reads_colors_typography_and_tokens(self):
        out = call(server.get_design_tokens, LEAVE)
        self.assertEqual(out["colors"][0]["color"], "#0078d4")
        self.assertEqual(out["typographies"][0]["fontFamily"], "Inter")
        self.assertIn("brand", out["tokens"]["color"])

    def test_another_teams_file_is_refused_with_no_content(self):
        for tool in (server.get_design, server.get_design_tokens):
            with self.assertRaisesRegex(server.ToolError, "not in the pinned team") as ctx:
                call(tool, SECRET)
            self.assertNotIn("Other team", str(ctx.exception))

    def test_a_malformed_file_id_never_reaches_penpot(self):
        before = len(Penpot.commands)
        with self.assertRaises(server.ToolError):
            call(server.get_design, "../../delete-file")
        self.assertEqual(len(Penpot.commands), before)

    def test_only_read_commands_are_ever_sent(self):
        call(server.list_designs)
        call(server.get_design, LEAVE)
        call(server.get_design_tokens, LEAVE)
        self.assertLessEqual(set(Penpot.commands), server.READ_COMMANDS)
        with self.assertRaises(server.Refused):
            server.rpc("delete-file", id=LEAVE)

    def test_a_rejected_token_is_an_error_without_the_token(self):
        os.environ["PENPOT_TOKEN"] = "wrong-token-value"
        try:
            with self.assertRaises(server.ToolError) as ctx:
                call(server.list_designs)
        finally:
            os.environ["PENPOT_TOKEN"] = TOKEN
        self.assertIn("HTTP 401", str(ctx.exception))
        self.assertNotIn("wrong-token-value", str(ctx.exception))

    def test_a_redirect_is_not_followed_with_the_token(self):
        Penpot.redirect = True
        try:
            with self.assertRaisesRegex(server.ToolError, "HTTP 302"):
                call(server.list_designs)
        finally:
            Penpot.redirect = False

    def test_long_text_is_capped(self):
        f = json.loads(json.dumps(FILES[LEAVE]))
        f["data"]["pagesIndex"]["p1"]["objects"][TEXT]["content"] = leaf("x" * 1000)
        text = server.shape_design(f)["pages"][0]["frames"][0]["texts"][0]
        self.assertLessEqual(len(text), server.MAX_TEXT)


if __name__ == "__main__":
    unittest.main()
