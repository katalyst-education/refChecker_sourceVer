"""The installed SDKs of the LLM providers accept our calls; their major versions change what they take (QA B102)."""
import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler

import pytest

from refchecker.llm.base import create_llm_provider

CHAT = {"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [
    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}
MESSAGE = {"id": "1", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
           "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 1, "output_tokens": 1}}


@pytest.fixture
def server(monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = json.dumps(MESSAGE if self.path.endswith("/messages") else CHAT).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    http = socketserver.TCPServer(("127.0.0.1", 0), Handler)  # HTTPServer would look up its host name.
    threading.Thread(target=http.serve_forever, daemon=True).start()
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    address = f"http://127.0.0.1:{http.server_address[1]}"
    monkeypatch.setenv("ANTHROPIC_BASE_URL", address)
    yield address, requests
    http.shutdown()
    http.server_close()


@pytest.mark.parametrize("name, package, suffix, path", [
    ("openai", "openai", "/v1", "/v1/chat/completions"), ("lmstudio", "openai", "/v1", "/v1/chat/completions"),
    ("anthropic", "anthropic", "", "/v1/messages"),
])
def test_the_installed_sdk_takes_the_call(server, name, package, suffix, path):
    pytest.importorskip(package)
    address, requests = server
    provider = create_llm_provider(name, {"api_key": "sk-synthetic", "model": "synthetic-model", "endpoint": address + suffix})
    assert provider is not None and provider.client is not None
    assert provider._call_llm("Respond with only the word 'ok'.") == "ok"
    assert (path, "synthetic-model") in [(seen, body["model"]) for seen, body in requests if "model" in body]


@pytest.mark.parametrize("offered", [True, False])
def test_the_temperature_goes_to_sdks_that_take_it(offered):
    from types import SimpleNamespace

    provider = create_llm_provider("anthropic", {"model": "synthetic-model"})
    sent = {}

    def create(*, model, max_tokens, system, messages, **others):
        sent.update(others)
        return SimpleNamespace(content=[SimpleNamespace(text="ok")], stop_reason="end_turn")

    def create_with_temperature(*, model, max_tokens, system, messages, temperature):
        sent["temperature"] = temperature
        return create(model=model, max_tokens=max_tokens, system=system, messages=messages)

    def create_without(*, model, max_tokens, system, messages):
        return create(model=model, max_tokens=max_tokens, system=system, messages=messages)

    provider.client = SimpleNamespace(messages=SimpleNamespace(create=create_with_temperature if offered else create_without))
    assert provider._call_llm("text") == "ok"
    assert sent == ({"temperature": provider.temperature} if offered else {})
