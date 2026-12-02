"""Everything in the building: the model on your own machine, and the lock that nothing else is ever called.

The last test runs the whole loop (write, check, simulate, gate) against a model server on this machine with
every API key removed and every connection to another machine refused."""

from __future__ import annotations

import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from typer.testing import CliRunner

from caap.config import ROLES, ConfigError, load_config
from caap.llm import LLM, LLMError, stub_policy_reply
from caap.paths import config_dir

LOCAL = "nemotron_super_vl_local"


def cfg(**env):
    return load_config(config_dir(), env=env)


def test_the_local_model_is_the_same_open_model_and_needs_no_key():
    c = cfg()
    local, cloud = c.model(LOCAL), c.model("nemotron_super_vl_nebius")
    assert local.open_weights and local.vision and local.id == cloud.id
    assert c.has_key(local.provider) and c.provider("local").base_url == "http://localhost:8000/v1"
    assert c.describe_model(LOCAL) == "Nemotron 3.5 Super VL via your own machine"
    assert cfg(CAAP_LOCAL_BASE_URL="http://gpu-box:8000/v1").provider("local").base_url == "http://gpu-box:8000/v1"


def test_one_switch_points_every_role_at_one_model():
    c = cfg(CAAP_ONLY_MODEL=LOCAL, CAAP_CODER="claude_sonnet", NEBIUS_API_KEY="k", ANTHROPIC_API_KEY="k")
    assert {c.resolve_role(role) for role in ROLES} == {LOCAL}, "even a role set in the environment"
    assert c.fallback_chain() == [LOCAL], "no silent way out when the local server is down"
    assert c.resolve_role("coder", LOCAL + ":none") == LOCAL + ":none", "its reasoning setting is still yours"


@pytest.mark.parametrize("other", ["nemotron_super_vl_nebius", "claude_sonnet", "stub"])
def test_the_lock_refuses_every_other_model(other):
    c = cfg(CAAP_ONLY_MODEL=LOCAL, NEBIUS_API_KEY="k", ANTHROPIC_API_KEY="k")
    with pytest.raises(ConfigError, match="may not be called"):
        c.resolve_role("coder", other)
    with pytest.raises(ConfigError, match="may not be called"):
        c.with_overrides({"supervisor": other}, strict=True).resolve_role("supervisor")


def test_the_last_gate_builds_no_client_for_another_endpoint():
    built = []
    llm = LLM(cfg(CAAP_ONLY_MODEL=LOCAL, NEBIUS_API_KEY="k"), client_factory=lambda provider, key: built.append(provider.name))
    with pytest.raises(LLMError, match="never contacted"):
        llm._client("nebius")
    assert built == []
    llm._client("local")
    assert built == ["local"]


# ------------------------------------------------------------------ the whole loop, offline
class ModelServer(BaseHTTPRequestHandler):
    """A stand-in for vLLM on this machine: the OpenAI chat endpoint, always the same answer."""

    asked: list[dict] = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ModelServer.asked.append({"path": self.path, "model": body["model"]})
        reply = {
            "id": "1", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": stub_policy_reply()}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 700, "total_tokens": 1600},
        }  # fmt: skip
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_the_whole_loop_runs_without_a_connection_to_another_machine(tmp_path, monkeypatch):
    from caap.cli import app

    server = ThreadingHTTPServer(("127.0.0.1", 0), ModelServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ModelServer.asked = []
    outside: list = []
    connect = socket.socket.connect

    def only_this_machine(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "::1", "localhost"):
            outside.append(address)
            raise OSError(f"refused: {address} is another machine")
        return connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", only_this_machine)
    for name in [n for n in os.environ if n.endswith("_API_KEY") or n.startswith("CAAP_") and n != "CAAP_CONFIG_DIR"]:
        monkeypatch.delenv(name)
    for name in ("NEBIUS_API_KEY", "NVIDIA_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")  # a .env file must not bring them back
    monkeypatch.setenv("CAAP_ONLY_MODEL", LOCAL)
    monkeypatch.setenv("CAAP_LOCAL_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("CAAP_NOTES", str(tmp_path / "notes.md"))
    try:
        result = CliRunner().invoke(app, ["--ui", "plain", "run", "--sim-only", "--phases", "correctness", "--max-iters", "2"])
    finally:
        server.shutdown()
    assert result.exit_code == 0, result.output
    assert outside == [], "nothing may try to leave this machine"
    assert ModelServer.asked and {a["model"] for a in ModelServer.asked} == {"nvidia/Nemotron-3.5-Super-VL"}
    run = next(p for p in (tmp_path / "runs").iterdir() if p.is_dir())
    assert (run / "policy_final.py").exists(), "a policy came out, and it passed the simulation gate"
    assert "your own machine" in result.output
