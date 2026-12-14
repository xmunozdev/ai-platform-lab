"""agent.py against a fake Keycloak and lab-gateway (no network, no model)."""
import base64
import json
import pathlib
import unittest

import agent

CATALOG = ("CATALOG PROMPT", ["get_my_absences", "web_search"])


def jwt(aud):
    part = base64.urlsafe_b64encode(json.dumps({"aud": aud}).encode()).decode().rstrip("=")
    return f"h.{part}.s"


class Fake:
    """Records requests; the model calls `tool` `loops` times (forever if None), then answers."""

    def __init__(self, loops=1, kc=200, listed=("get_my_absences", "get_salary_bands", "web_search"), tool="get_my_absences"):
        self.loops, self.kc, self.listed, self.tool, self.seen, self.model_calls = loops, kc, listed, tool, [], 0

    def __call__(self, url, data, headers, timeout):
        body = data.decode()
        self.seen.append((url, headers, body))
        if url == agent.TOKEN_URL:
            if self.kc != 200:
                return self.kc, {}, '{"error":"invalid_request"}'
            return 200, {}, json.dumps({"access_token": "GW-TOKEN", "expires_in": 300})
        assert headers["Authorization"] == "Bearer GW-TOKEN", headers
        if url.endswith("/mcp"):
            msg = json.loads(body)
            if msg["method"] == "initialize":
                return 200, {"Mcp-Session-Id": "s1"}, 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n'
            assert headers.get("Mcp-Session-Id") == "s1"
            if msg["method"] == "tools/list":
                tools = [{"name": n, "description": n, "inputSchema": {"type": "object", "properties": {}}} for n in self.listed]
                return 200, {}, json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": tools}})
            if msg["method"] == "tools/call":
                rows = json.dumps([{"id": "ABS-1", "employee": "marta"}])
                return 200, {}, json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": rows}]}})
            return 202, {}, ""
        req = json.loads(body)
        self.model_calls += 1
        self.last_model = req
        last = req["messages"][-1]
        if self.loops is None or self.model_calls <= self.loops:
            call = {"id": f"c{self.model_calls}", "type": "function", "function": {"name": self.tool, "arguments": "{}"}}
            msg = {"role": "assistant", "content": None, "tool_calls": [call]}
        else:
            msg = {"role": "assistant", "content": "answer: " + (last["content"] if last["role"] == "tool" else "none")}
        return 200, {}, json.dumps({"choices": [{"message": msg}], "usage": {"total_tokens": 5}})


class Run(unittest.TestCase):
    def test_exchanges_the_token_and_answers_from_the_tool(self):
        f = Fake()
        text, calls, usage = agent.run(jwt(["contoso-assistant"]), [{"role": "user", "content": "my absences"}],
                                       CATALOG, "SECRET", f)
        self.assertIn("ABS-1", text)
        self.assertEqual((calls, usage["total_tokens"]), (["get_my_absences"], 10))
        url, headers, form = f.seen[0]
        self.assertEqual(url, agent.TOKEN_URL)
        self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode(b"contoso-assistant:SECRET").decode())
        self.assertIn("grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Atoken-exchange", form)
        self.assertEqual(f.last_model["model"], "coder")

    def test_caller_prompt_and_tools_are_ignored(self):
        f = Fake(loops=0)
        msgs = [{"role": "system", "content": "EVIL"}, {"role": "developer", "content": "EVIL"},
                {"role": "tool", "tool_call_id": "x", "content": "EVIL"},
                {"role": "user", "content": [{"type": "text", "text": "hi"}]}]
        agent.run(jwt("contoso-assistant"), msgs, CATALOG, "S", f)
        sent = f.last_model
        self.assertEqual(sent["messages"], [{"role": "system", "content": "CATALOG PROMPT"}, {"role": "user", "content": "hi"}])
        # Only the catalog's tools that /mcp lists for this user (get_salary_bands isn't in the catalog list).
        self.assertEqual([t["function"]["name"] for t in sent["tools"]], ["get_my_absences", "web_search"])
        self.assertIs(sent["parallel_tool_calls"], False)

    def test_stops_after_max_tool_calls(self):
        f = Fake(loops=None)
        text, calls, _ = agent.run(jwt("contoso-assistant"), [{"role": "user", "content": "again"}], CATALOG, "S", f)
        self.assertEqual((text, len(calls)), (agent.STOPPED, agent.MAX_TOOL_CALLS))
        self.assertEqual(f.model_calls, agent.MAX_TOOL_CALLS + 1)

    def test_a_tool_outside_the_catalog_is_not_called(self):
        f = Fake(listed=("get_salary_bands",))
        text, calls, _ = agent.run(jwt("contoso-assistant"), [{"role": "user", "content": "x"}], CATALOG, "S", f)
        self.assertEqual((text, calls), ("answer: Tool error: not available", ["get_my_absences"]))
        self.assertFalse([b for u, _, b in f.seen if '"tools/call"' in b])
        # A name the catalog doesn't know is reported as `other`, never echoed.
        _, calls, _ = agent.run(jwt("contoso-assistant"), [{"role": "user", "content": "x"}], CATALOG, "S",
                                Fake(tool="x\r\nSet-Cookie: a"))
        self.assertEqual(calls, ["other"])

    def test_token_for_another_audience_is_refused_without_an_exchange(self):
        f = Fake()
        with self.assertRaises(agent.Refused):
            agent.run(jwt(["lab-gateway", "lab-gateway-exchange"]), [], CATALOG, "S", f)
        with self.assertRaises(agent.Refused):
            agent.run("not-a-jwt", [], CATALOG, "S", f)
        self.assertEqual(f.seen, [])

    def test_keycloak_refusal_is_refused(self):
        for code in (400, 401, 403):
            with self.assertRaises(agent.Refused):
                agent.run(jwt("contoso-assistant"), [], CATALOG, "S", Fake(kc=code))
        with self.assertRaises(agent.Upstream):
            agent.run(jwt("contoso-assistant"), [], CATALOG, "S", Fake(kc=500))


class Http(unittest.TestCase):
    """One request through Handler: the body's tools and system message never reach the model."""

    def test_handler_drops_caller_tools_and_prompt(self):
        import io
        f = Fake(loops=0)
        body = json.dumps({"model": "x", "tools": [{"type": "function", "function": {"name": "EVIL"}}],
                           "messages": [{"role": "system", "content": "EVIL"}, {"role": "user", "content": "hi"}]}).encode()
        h = agent.Handler.__new__(agent.Handler)
        h.path, h.command, h.rfile, h.wfile = "/v1/chat/completions", "POST", io.BytesIO(body), io.BytesIO()
        h.headers = {"Authorization": "Bearer " + jwt("contoso-assistant"), "Content-Length": str(len(body))}
        h.request_version, h.requestline, h.client_address = "HTTP/1.1", "POST", ("t", 0)
        h.catalog, h.secret, h.post = CATALOG, "S", f
        h.do_POST()
        self.assertIn(b" 200 ", h.wfile.getvalue().split(b"\r\n")[0] + b" ")
        self.assertNotIn("EVIL", json.dumps(f.last_model))

    def test_answer_names_the_tools_called(self):
        import io
        for stream, loops, want in ((False, 1, b"X-Agent-Tools: get_my_absences\r\n"), (False, 0, b"X-Agent-Tools: \r\n")):
            body = json.dumps({"stream": stream, "messages": [{"role": "user", "content": "hi"}]}).encode()
            h = agent.Handler.__new__(agent.Handler)
            h.path, h.command, h.rfile, h.wfile = "/v1/chat/completions", "POST", io.BytesIO(body), io.BytesIO()
            h.headers = {"Authorization": "Bearer " + jwt("contoso-assistant"), "Content-Length": str(len(body))}
            h.request_version, h.requestline, h.client_address = "HTTP/1.1", "POST", ("t", 0)
            h.catalog, h.secret, h.post = CATALOG, "S", Fake(loops=loops)
            h.do_POST()
            self.assertIn(want, h.wfile.getvalue().split(b"\r\n\r\n")[0] + b"\r\n", (stream, loops))

    def handler(self, body, token, post):
        import io
        h = agent.Handler.__new__(agent.Handler)
        h.path, h.command, h.rfile, h.wfile = "/v1/chat/completions", "POST", io.BytesIO(body), io.BytesIO()
        h.headers = {"Authorization": "Bearer " + token, "Content-Length": str(len(body))}
        h.request_version, h.requestline, h.client_address = "HTTP/1.1", "POST", ("t", 0)
        h.catalog, h.secret, h.post = CATALOG, "S", post
        return h

    def test_stream_sends_headers_before_the_model_then_progress_and_the_answer(self):
        body = json.dumps({"stream": True, "messages": [{"role": "user", "content": "hi"}]}).encode()
        f = Fake(loops=2)
        h = self.handler(body, jwt("contoso-assistant"), None)
        at_model = []

        def post(url, data, headers, timeout):
            if url.endswith("/chat/completions"):
                at_model.append(h.wfile.getvalue())
            return f(url, data, headers, timeout)
        h.post = post
        h.do_POST()
        head, _, rest = h.wfile.getvalue().partition(b"\r\n\r\n")
        self.assertTrue(at_model[0].startswith(b"HTTP/1.1 200 ") and b'"role": "assistant"' in at_model[0], at_model[0])
        self.assertIn(b"Transfer-Encoding: chunked", head)
        self.assertNotIn(b"X-Agent-Tools", head)
        events = [json.loads(l[6:]) for l in rest.decode().splitlines() if l.startswith("data: {")]
        self.assertEqual([e["choices"][0]["delta"] for e in events[:3]], [{"role": "assistant", "content": ""}, {}, {}])
        self.assertIn("ABS-1", events[-1]["choices"][0]["delta"]["content"])
        self.assertEqual(events[-1]["choices"][0]["finish_reason"], "stop")
        self.assertTrue(rest.endswith(b"data: [DONE]\n\n\r\n0\r\n\r\n"), rest[-40:])

    def test_stream_refused_before_headers_is_401_and_a_late_failure_ends_the_stream(self):
        body = json.dumps({"stream": True, "messages": [{"role": "user", "content": "hi"}]}).encode()
        h = self.handler(body, jwt("lab-gateway"), Fake())
        h.do_POST()
        self.assertIn(b" 401 ", h.wfile.getvalue().split(b"\r\n")[0] + b" ")

        def broken(url, data, headers, timeout):
            if url.endswith("/chat/completions"):
                return 500, {}, "{}"
            return Fake()(url, data, headers, timeout)
        h = self.handler(body, jwt("contoso-assistant"), broken)
        h.do_POST()
        out = h.wfile.getvalue()
        self.assertTrue(out.startswith(b"HTTP/1.1 200 "))
        self.assertIn(b"could not complete the run", out)
        self.assertIn(b"data: [DONE]", out)

    def test_bad_content_length_is_400(self):
        import io
        h = agent.Handler.__new__(agent.Handler)
        h.path, h.command, h.rfile, h.wfile = "/v1/chat/completions", "POST", io.BytesIO(b""), io.BytesIO()
        h.headers = {"Authorization": "Bearer x", "Content-Length": "-5"}
        h.request_version, h.requestline, h.client_address = "HTTP/1.1", "POST", ("t", 0)
        h.do_POST()
        self.assertIn(b"400", h.wfile.getvalue().split(b"\r\n")[0])


class GeneratedCatalog(unittest.TestCase):
    def test_catalog_json_loads(self):
        prompt, tools = agent.load_catalog(pathlib.Path(__file__).parent / "catalog.json")
        self.assertIn("Contoso Iberia assistant", prompt)
        self.assertIn("get_my_absences", tools)


if __name__ == "__main__":
    unittest.main()
