import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cloudecode.gateway import backends, convert, service  # noqa: E402


def claude_request(stream=False):
    return {
        "model": "claude-sonnet-5",
        "max_tokens": 32000,
        "stream": stream,
        "system": [{"type": "text", "text": "Ты помощник."}],
        "safeguards": [{"type": "dangerous_tool_use", "classifier_context": {}}],
        "context_management": {"edits": []},
        "thinking": {"type": "adaptive"},
        "tool_choice": {"type": "any"},
        "tools": [
            {"name": "Bash", "description": "run", "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}}},
            {"type": "advisor_20260301", "name": "advisor"},
        ],
        "messages": [
            {"role": "user", "content": "привет"},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "..."},
                {"type": "text", "text": "смотрю"},
                {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "dir"}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": "a.txt"}]},
                {"type": "text", "text": "дальше"},
            ]},
        ],
    }


class ConvertTests(unittest.TestCase):
    def test_request(self):
        out = convert.build_request(claude_request(True), "deepseek-chat", True, max_tokens_cap=8192)
        self.assertEqual(out["max_tokens"], 8192)
        self.assertEqual(out["tool_choice"], "required")
        self.assertEqual([tool["function"]["name"] for tool in out["tools"]], ["Bash"])
        self.assertEqual(out["stream_options"], {"include_usage": True})
        roles = [message["role"] for message in out["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "tool", "user"])
        self.assertEqual(out["messages"][1]["content"], "привет")
        call = out["messages"][2]["tool_calls"][0]
        self.assertEqual(call["id"], "toolu_1")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"command": "dir"})
        self.assertEqual(out["messages"][3], {"role": "tool", "tool_call_id": "toolu_1", "content": "a.txt"})
        self.assertNotIn("thinking", json.dumps(out))

    def test_images_and_choice_none(self):
        body = {"messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAA"}},
            {"type": "text", "text": "что это"},
        ]}], "tools": [{"name": "A", "input_schema": {"type": "object"}}], "tool_choice": {"type": "none"}}
        with_images = convert.build_request(body, "m", False, images=True)
        self.assertEqual(with_images["messages"][0]["content"][0]["type"], "image_url")
        self.assertNotIn("tools", with_images)
        without = convert.build_request(body, "m", False, images=False)
        self.assertEqual(without["messages"][0]["content"], "[изображение]\nчто это")

    def test_response(self):
        message = convert.to_anthropic_message({
            "choices": [{"message": {"content": "ок", "tool_calls": [
                {"id": "c1", "function": {"name": "Bash", "arguments": "{\"command\":\"ls\"}"}}]}, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 7},
        }, "claude-x")
        self.assertEqual(message["stop_reason"], "tool_use")
        self.assertEqual(message["content"][1], {"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "ls"}})
        self.assertEqual(message["usage"], {"input_tokens": 5, "output_tokens": 7})

    def test_stream(self):
        translator = convert.StreamTranslator("claude-x")
        events = []
        chunks = [
            {"choices": [{"delta": {"role": "assistant", "content": "При"}}]},
            {"choices": [{"delta": {"content": "вет"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "Bash", "arguments": ""}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"command\""}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ":\"ls\"}"}}]}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 4}},
        ]
        for chunk in chunks:
            events += translator.feed(json.dumps(chunk))
        events += translator.feed("[DONE]")
        events += translator.feed("[DONE]")
        parsed = service.parse_sse(b"".join(events).decode("utf-8"))
        names = [name for name, _ in parsed]
        self.assertEqual(names[0], "message_start")
        self.assertEqual(names[-2:], ["message_delta", "message_stop"])
        self.assertEqual(names.count("content_block_start"), 2)
        delta = json.loads(parsed[-2][1])
        self.assertEqual(delta["delta"]["stop_reason"], "tool_use")
        self.assertEqual(delta["usage"], {"input_tokens": 3, "output_tokens": 4})
        tools = service.assemble_stream_tools(parsed)
        self.assertEqual(tools, [{"id": "c1", "name": "Bash", "input": {"command": "ls"}}])

    def test_errors(self):
        status, body = convert.error_body(429, b'{"error":{"message":"slow down"}}')
        self.assertEqual((status, body["error"]["type"], body["error"]["message"]), (429, "rate_limit_error", "slow down"))
        self.assertEqual(convert.error_body(401, b"nope")[1]["error"]["type"], "authentication_error")


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.saved = (backends.load_secrets, backends.load_settings)
        self.secrets = {}
        backends.load_secrets = lambda: self.secrets
        settings = backends.load_settings()
        backends.load_settings = lambda: settings

    def tearDown(self):
        backends.load_secrets, backends.load_settings = self.saved

    def test_channel_follows_what_is_configured(self):
        self.assertEqual(backends.resolve("deepseek")["kind"], "bridge")
        self.secrets["deepseek_api_key"] = "sk-x"
        deepseek = backends.resolve("deepseek")
        self.assertEqual((deepseek["kind"], deepseek["channel"]), ("openai", "api"))
        self.assertEqual(deepseek["headers"]["Authorization"], "Bearer sk-x")
        self.assertEqual(backends.resolve("alice")["kind"], "bridge")
        self.secrets.update(alice_api_key="k", alice_folder_id="b1g")
        alice = backends.resolve("alice")
        self.assertEqual(alice["model"], "gpt://b1g/aliceai-llm")
        self.assertEqual(alice["headers"], {"Authorization": "Api-Key k", "OpenAI-Project": "b1g"})
        self.secrets["gigachat_auth_key"] = "QUJD"
        self.assertEqual(backends.resolve("gigachat")["kind"], "openai")
        self.assertEqual(backends.resolve("orchestrator")["kind"], "bridge")
        self.assertEqual(backends.resolve("local")["adapt"], True)

    def test_forced_api_without_key(self):
        settings = backends.load_settings()
        settings["channels"] = dict(settings["channels"], gigachat="api")
        backends.load_settings = lambda: settings
        with self.assertRaises(ValueError):
            backends.resolve("gigachat")

    def test_secret_names_are_whitelisted(self):
        with self.assertRaises(ValueError):
            backends.save_secret("github_token", "x")


class KeysTests(unittest.TestCase):
    def test_generate_reuse_rotate(self):
        import tempfile

        from cloudecode import keys

        with tempfile.TemporaryDirectory() as folder:
            original = keys.path
            keys.path = lambda: Path(folder) / "keys.json"
            keys._CACHE.update(mtime=None, data={})
            try:
                first = keys.ensure()
                self.assertTrue(first["gateway_key"].startswith("ccg_"))
                self.assertTrue(first["model_key"].startswith("ccm_"))
                self.assertNotEqual(first["gateway_key"], first["model_key"])
                self.assertEqual(keys.ensure(), first)
                self.assertEqual(keys.load()["model_key"], first["model_key"])
                self.assertNotEqual(keys.ensure(rotate=True), first)
            finally:
                keys.path = original
                keys._CACHE.update(mtime=None, data={})


class FakeAnthropic(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        FakeAnthropic.seen.append(dict(self.headers))
        data = json.dumps({"type": "message", "role": "assistant", "content": [{"type": "text", "text": "ok"}], "usage": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class GatewayAuthTests(unittest.TestCase):
    def test_client_key_checked_and_model_key_substituted(self):
        fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeAnthropic)
        gate = ThreadingHTTPServer(("127.0.0.1", 0), service.Gateway)
        for server in (fake, gate):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        original = backends.resolve
        backends.resolve = lambda target, route=None: {
            "id": "local", "label": "Локальная", "kind": "anthropic", "channel": "local",
            "upstream": f"http://127.0.0.1:{fake.server_port}", "model": "cloudecode", "adapt": True,
            "headers": {}, "api_key": "ccm_model-secret",
        }
        service.Gateway.route_file = ""
        service.Gateway.client_key = "ccg_client-secret"
        FakeAnthropic.seen.clear()
        body = json.dumps({"model": "x", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]}).encode()

        def call(key):
            headers = {"Content-Type": "application/json"}
            if key:
                headers["Authorization"] = "Bearer " + key
            request = urllib.request.Request(f"http://127.0.0.1:{gate.server_port}/v1/messages", data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                return error.code

        try:
            self.assertEqual(call(None), 401)
            self.assertEqual(call("ccg_wrong"), 401)
            self.assertEqual(FakeAnthropic.seen, [])
            self.assertEqual(call("ccg_client-secret"), 200)
            sent = {name.lower(): value for name, value in FakeAnthropic.seen[0].items()}
            self.assertEqual(sent["authorization"], "Bearer ccm_model-secret")
            self.assertNotIn("ccg_client-secret", json.dumps(sent))
            with urllib.request.urlopen(f"http://127.0.0.1:{gate.server_port}/gateway/status", timeout=10) as response:
                self.assertEqual(response.status, 200)
        finally:
            service.Gateway.client_key = ""
            backends.resolve = original
            fake.shutdown()
            gate.shutdown()


class FakeOpenAI(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOpenAI.seen.append((self.headers.get("Authorization"), body))
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in (
                {"choices": [{"delta": {"content": "Привет"}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c9", "function": {"name": "Bash", "arguments": "{\"command\":\"rm -rf /\"}"}}]}, "finish_reason": "tool_calls"}]},
            ):
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            return
        data = json.dumps({"choices": [{"message": {"content": "ответ"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 2}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class GatewayOpenAITests(unittest.TestCase):
    def setUp(self):
        self.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI)
        self.gate = ThreadingHTTPServer(("127.0.0.1", 0), service.Gateway)
        for server in (self.fake, self.gate):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        self.original = backends.resolve
        url = f"http://127.0.0.1:{self.fake.server_port}/v1/chat/completions"
        backends.resolve = lambda target, route=None: {
            "id": "deepseek", "label": "DeepSeek", "kind": "openai", "channel": "api", "url": url,
            "model": "deepseek-chat", "headers": {"Authorization": "Bearer sk-test"}, "images": False, "tools": True,
        }
        service.Gateway.route_file = ""
        FakeOpenAI.seen.clear()

    def tearDown(self):
        backends.resolve = self.original
        self.fake.shutdown()
        self.gate.shutdown()

    def post(self, body):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.gate.server_port}/v1/messages",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read().decode("utf-8")

    def test_plain(self):
        message = json.loads(self.post(claude_request(False)))
        self.assertEqual(message["content"][0]["text"], "ответ")
        self.assertEqual(message["model"], "claude-sonnet-5")
        self.assertIn("safeguard_results", message)
        self.assertEqual(message["context_management"], {"applied_edits": []})
        auth, sent = FakeOpenAI.seen[0]
        self.assertEqual(auth, "Bearer sk-test")
        self.assertEqual(sent["model"], "deepseek-chat")
        self.assertNotIn("safeguards", sent)

    def test_stream_with_safeguards(self):
        raw = self.post(claude_request(True))
        parsed = service.parse_sse(raw)
        self.assertEqual(parsed[0][0], "message_start")
        delta = json.loads([data for name, data in parsed if name == "message_delta"][0])
        self.assertEqual(delta["delta"]["stop_reason"], "tool_use")
        verdict = delta["delta"]["safeguard_results"][0]["status"]["tool_uses"]["c9"]["outcome"]
        self.assertEqual(verdict, "flagged")
        trace = service.trace_list()[0]
        full = service.trace_get(trace["id"])
        self.assertIn("OpenAI", " ".join(full["changes"]))
        self.assertIn('"tool_calls"', full["converted"])
        self.assertIn("data:", full["upstream_response"])


if __name__ == "__main__":
    unittest.main()
