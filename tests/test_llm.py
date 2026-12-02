import copy
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from caap.config import load_config
from caap.events import EventBus, LLMCall, Notice
from caap.llm import (
    LLM,
    JSONParseError,
    LLMError,
    ScriptedLLM,
    detect_mime,
    encode_image,
    encode_png,
    parse_json_block,
    strip_think,
    stub_policy_reply,
)
from caap.records import LLMRecord, read_jsonl
from caap.sandbox import check_ast
from caap.types import LLMResult

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
NEBIUS = "nemotron_super_vl_nebius"
KEYS = {"NEBIUS_API_KEY": "k-nebius", "NVIDIA_API_KEY": "k-nvidia", "ANTHROPIC_API_KEY": "k-claude"}

PNG = encode_png(np.zeros((4, 6, 3), dtype=np.uint8))
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16


# ------------------------------------------------------------------------------------------ fakes
class HTTPError(Exception):
    """Looks like openai.APIStatusError: a status code and a body."""

    def __init__(self, status, message="boom", headers=None):
        super().__init__(f"Error code: {status} - {message}")
        self.status_code = status
        self.body = {"error": {"message": message}}
        self.response = SimpleNamespace(status_code=status, headers=headers or {})


def reply(text, tin=100, tout=50, reasoning=0, cached=0, finish="stop", reasoning_content=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=text, reasoning_content=reasoning_content),
                finish_reason=finish,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=tin,
            completion_tokens=tout,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning),
            prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
        ),
    )


class FakeClient:
    """A stand-in for openai.OpenAI: replays a script and records every request."""

    def __init__(self, script=(), delay=0.0):
        self.script = list(script)
        self.requests = []
        self.delay = delay
        self.current = 0
        self.peak = 0
        self._lock = threading.Lock()
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        with self._lock:
            self.requests.append(copy.deepcopy(kwargs))
            self.current += 1
            self.peak = max(self.peak, self.current)
            item = self.script.pop(0) if self.script else reply("ok")
        try:
            if self.delay:
                time.sleep(self.delay)
            if isinstance(item, BaseException):
                raise item
            return item
        finally:
            with self._lock:
                self.current -= 1


class Rig:
    def __init__(self, tmp_path, clients=None, env=None, strict=False, **llm_kwargs):
        self.cfg = load_config(REPO_CONFIG, env={**KEYS, **(env or {})}, strict=strict)
        self.clients = clients or {}
        self.events = []
        self.bus = EventBus([self.events.append], threaded=False)
        self.sleeps = []
        self.run_dir = tmp_path / "run"
        self.llm = LLM(
            self.cfg,
            run_dir=self.run_dir,
            bus=self.bus,
            client_factory=lambda provider, key: self.clients.setdefault(provider.name, FakeClient()),
            sleep=self.sleeps.append,
            **llm_kwargs,
        )

    def records(self):
        return [LLMRecord.from_dict(r) for r in read_jsonl(self.run_dir / "llm.jsonl")]

    def notices(self):
        return [e.message for e in self.events if isinstance(e, Notice)]


MSG = [{"role": "system", "content": "sys"}, {"role": "user", "content": "write a policy"}]


# --------------------------------------------------------------------------------------- the basics
def test_chat_returns_text_usage_and_cost(tmp_path):
    rig = Rig(tmp_path, {"nebius": FakeClient([reply("hello", tin=1000, tout=500, reasoning=120)])})
    res = rig.llm.chat("coder", MSG)
    assert isinstance(res, LLMResult)
    assert res.text == "hello" and res.model_key == NEBIUS and res.model_id == "nvidia/Nemotron-3.5-Super-VL"
    assert (res.tokens_in, res.tokens_out, res.reasoning_tokens) == (1000, 500, 120)
    assert res.usd == pytest.approx(1000 * 0.30 / 1e6 + 500 * 0.90 / 1e6)
    assert res.finish_reason == "stop" and res.latency_s >= 0
    assert rig.llm.usd_total == pytest.approx(res.usd)


def test_cached_tokens_use_the_cached_price(tmp_path):
    rig = Rig(tmp_path, {"nebius": FakeClient([reply("x", tin=1000, tout=0, cached=400)])})
    res = rig.llm.chat("coder", MSG)
    assert res.usd == pytest.approx((600 * 0.30 + 400 * 0.06) / 1e6)


def test_llm_jsonl_and_events(tmp_path):
    rig = Rig(tmp_path, {"nebius": FakeClient([reply("hi", tin=10, tout=5, reasoning=2)])})
    res = rig.llm.chat("judge", MSG, purpose="judge")
    (rec,) = rig.records()
    assert rec.ok and rec.role == "judge" and rec.purpose == "judge" and rec.model_key == NEBIUS
    assert (rec.tokens_in, rec.tokens_out, rec.reasoning_tokens) == (10, 5, 2)
    assert rec.usd == pytest.approx(res.usd) and rec.run_id == "run"
    calls = [e for e in rig.events if isinstance(e, LLMCall)]
    assert [c.status for c in calls] == ["started", "finished"]
    assert calls[1].model == NEBIUS and calls[1].tokens_out == 5 and calls[1].usd == pytest.approx(res.usd)


def test_no_run_dir_and_no_bus_are_fine(tmp_path):
    cfg = load_config(REPO_CONFIG, env=KEYS)
    llm = LLM(cfg, client_factory=lambda p, k: FakeClient([reply("fine")]))
    assert llm.chat("coder", MSG).text == "fine"
    assert not list(tmp_path.iterdir())


# --------------------------------------------------------------------------------- request building
def test_request_for_nemotron_follows_the_registry(tmp_path):
    client = FakeClient([reply("a"), reply("b"), reply("c")])
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("coder", MSG)
    rig.llm.chat("judge", MSG, purpose="judge")
    rig.llm.chat("agent", MSG, purpose="agent", max_tokens=4000)
    code, judge, agent = client.requests
    assert code["model"] == "nvidia/Nemotron-3.5-Super-VL"
    assert code["max_tokens"] == 16000, "reasoning shares max_tokens, so the model default is generous"
    assert code["temperature"] == 0.2 and code["timeout"] == 120
    assert code["extra_body"] == {"reasoning_effort": "low"}
    assert judge["extra_body"] == {"reasoning_effort": "none"}
    assert agent["extra_body"] == {"reasoning_effort": "low"} and agent["max_tokens"] == 4000
    assert code["messages"] == MSG


def test_models_without_the_capability_get_no_extras(tmp_path):
    clients = {"nebius": FakeClient(), "anthropic": FakeClient()}
    rig = Rig(tmp_path, clients)
    rig.llm.chat("fast", MSG)
    light = clients["nebius"].requests[0]
    assert light["model"] == "nvidia/Nemotron-3_5-Lightning"
    assert "extra_body" not in light and "temperature" not in light
    assert light["max_tokens"] == 8000
    rig2 = Rig(tmp_path / "b", {"anthropic": FakeClient()})
    rig2.llm.chat("claude_sonnet", MSG)
    claude = rig2.clients["anthropic"].requests[0]
    assert "temperature" not in claude and "extra_body" not in claude


def test_high_effort_variant_sends_high_with_a_longer_timeout(tmp_path):
    client = FakeClient()
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("nemotron_super_vl_nebius:high", MSG)
    (req,) = client.requests
    assert req["extra_body"] == {"reasoning_effort": "high"} and req["timeout"] == 300
    assert rig.records()[0].model_key == "nemotron_super_vl_nebius:high"


def test_json_schema_uses_response_format_only_when_declared(tmp_path):
    schema = {"type": "object", "properties": {"success": {"type": "boolean"}}, "required": ["success"]}
    clients = {"nebius": FakeClient()}
    rig = Rig(tmp_path, clients)
    rig.llm.chat("judge", MSG, purpose="judge", json_schema=schema)
    declared = clients["nebius"].requests[0]
    assert declared["response_format"]["type"] == "json_schema"
    assert declared["response_format"]["json_schema"]["schema"] == schema
    assert declared["messages"] == MSG, "no instruction text when the server enforces the schema"
    rig.llm.chat("kimi_k31_pro_nebius", MSG, json_schema=schema)
    undeclared = clients["nebius"].requests[1]
    assert "response_format" not in undeclared
    assert "JSON Schema" in undeclared["messages"][-1]["content"] and '"success"' in undeclared["messages"][-1]["content"]
    assert undeclared["messages"][-1]["content"].startswith("write a policy")


def test_images_become_data_urls_for_vision_models(tmp_path):
    client = FakeClient([reply("a"), reply("b")])
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("coder", MSG, images=[PNG, JPEG])
    content = client.requests[0]["messages"][-1]["content"]
    assert content[0] == {"type": "text", "text": "write a policy"}
    urls = [p["image_url"]["url"] for p in content[1:]]
    assert urls[0].startswith("data:image/png;base64,") and urls[1].startswith("data:image/jpeg;base64,")
    assert client.requests[0]["messages"][0] == MSG[0], "other messages are untouched"
    assert MSG[-1]["content"] == "write a policy", "the caller's messages are not mutated"


def test_images_are_dropped_with_a_note_for_text_only_models(tmp_path):
    client = FakeClient()
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("fast", MSG, images=[PNG])
    content = client.requests[0]["messages"][-1]["content"]
    assert isinstance(content, str) and "1 image(s) were attached" in content and "dropped" in content
    assert "data:image" not in str(client.requests[0])


def test_numpy_frames_are_encoded_for_the_caller(tmp_path):
    client = FakeClient()
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("coder", MSG, images=[np.full((8, 8, 3), 200, dtype=np.uint8)])
    url = client.requests[0]["messages"][-1]["content"][1]["image_url"]["url"]
    assert url.startswith("data:image/")


def test_mime_detection_and_png_encoder():
    assert detect_mime(PNG) == "image/png" and detect_mime(JPEG) == "image/jpeg"
    assert detect_mime(b"GIF89a") == "image/gif" and detect_mime(b"RIFF1234WEBPVP8 ") == "image/webp"
    assert PNG.startswith(b"\x89PNG\r\n\x1a\n") and PNG.endswith(b"IEND\xaeB`\x82")
    big = encode_image(np.zeros((720, 1280, 3), dtype=np.uint8), max_side=640)
    assert detect_mime(big) in ("image/png", "image/jpeg") and len(big) < 20_000


# ----------------------------------------------------------------------------- reply post-processing
def test_think_tags_and_reasoning_content_are_not_returned(tmp_path):
    raw = reply("<think>plan plan</think>\nAnswer: 42", reasoning_content="secret chain of thought")
    rig = Rig(tmp_path, {"nebius": FakeClient([raw])})
    assert rig.llm.chat("coder", MSG).text == "Answer: 42"


def test_strip_think_cases():
    assert strip_think("<think>a</think>b") == "b"
    assert strip_think("<THINK>a\nb</THINK>  c ") == "c"
    assert strip_think("<think>a</think>x<think>b</think>y") == "xy"
    assert strip_think("visible <think>cut off while thinking") == "visible"
    assert strip_think("template opened it\n</think>\nthe answer") == "the answer"
    assert strip_think("plain") == "plain"


def test_empty_reply_is_retried_once(tmp_path):
    client = FakeClient([reply("<think>only thinking</think>", tin=100, tout=900), reply("real answer", tin=100, tout=40)])
    rig = Rig(tmp_path, {"nebius": client})
    res = rig.llm.chat("coder", MSG)
    assert res.text == "real answer" and len(client.requests) == 2
    assert (res.tokens_in, res.tokens_out) == (200, 940), "both calls are paid for and counted"
    assert len(rig.records()) == 1, "one record per chat() call"


def test_empty_reply_after_a_length_stop_gets_a_bigger_budget(tmp_path):
    client = FakeClient([reply("", finish="length"), reply("fits now")])
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("coder", MSG, max_tokens=5000)
    assert [r["max_tokens"] for r in client.requests] == [5000, 10000]


def test_two_empty_replies_fail_the_model_and_the_chain_continues(tmp_path):
    clients = {"nebius": FakeClient([reply(""), reply(""), reply("from kimi")])}
    rig = Rig(tmp_path, clients)
    res = rig.llm.chat("coder", MSG)
    assert res.model_key == "kimi_k31_pro_nebius" and res.text == "from kimi"
    recs = rig.records()
    assert [r.ok for r in recs] == [False, True] and "empty reply" in recs[0].error


# ----------------------------------------------------------------------------- retries and fallback
def test_http_400_naming_the_reasoning_param_is_retried_once_without_it(tmp_path):
    bad = HTTPError(400, "Unrecognized request argument supplied: reasoning_effort")
    client = FakeClient([bad, reply("ok")])
    rig = Rig(tmp_path, {"nebius": client})
    res = rig.llm.chat("coder", MSG)
    assert res.text == "ok" and not rig.sleeps
    assert "extra_body" in client.requests[0] and "extra_body" not in client.requests[1]
    assert client.requests[1]["temperature"] == 0.2, "only the offending parameter is removed"


def test_other_400s_are_not_retried_and_fail_over(tmp_path):
    clients = {"nebius": FakeClient([HTTPError(400, "messages: content must be a string"), reply("from kimi")])}
    rig = Rig(tmp_path, clients)
    res = rig.llm.chat("coder", MSG)
    assert res.model_key == "kimi_k31_pro_nebius"
    assert [e.status for e in rig.events if isinstance(e, LLMCall)] == ["started", "failed", "started", "finished"]
    assert any("trying the next model" in n for n in rig.notices())


def test_provider_rejecting_max_tokens_gets_max_completion_tokens(tmp_path):
    err = HTTPError(400, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.")
    client = FakeClient([err, reply("ok")])
    rig = Rig(tmp_path, {"openai": client}, env={"OPENAI_API_KEY": "k"}, strict=True)
    rig.llm.chat("gpt", MSG)
    assert "max_tokens" not in client.requests[1] and client.requests[1]["max_completion_tokens"] == 8000


def test_provider_rejecting_response_format_falls_back_to_instruct_and_parse(tmp_path):
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    client = FakeClient([HTTPError(400, "response_format json_schema is not supported"), reply('{"ok": true}')])
    rig = Rig(tmp_path, {"nebius": client})
    res = rig.llm.chat("judge", MSG, purpose="judge", json_schema=schema)
    assert "response_format" not in client.requests[1]
    assert "JSON Schema" in client.requests[1]["messages"][-1]["content"]
    assert parse_json_block(res.text) == {"ok": True}


def test_rate_limit_backs_off_exponentially_then_succeeds(tmp_path):
    client = FakeClient([HTTPError(429), HTTPError(503), reply("finally")])
    rig = Rig(tmp_path, {"nebius": client})
    res = rig.llm.chat("coder", MSG)
    assert res.text == "finally" and res.model_key == NEBIUS
    assert rig.sleeps == [2.0, 4.0]
    assert res.latency_s >= 6.0, "waiting counts as latency: the caller waited"


def test_retry_after_header_is_honoured(tmp_path):
    client = FakeClient([HTTPError(429, headers={"retry-after": "7"}), reply("ok")])
    rig = Rig(tmp_path, {"nebius": client})
    rig.llm.chat("coder", MSG)
    assert rig.sleeps == [7.0]


@pytest.mark.parametrize("status", [429, 500, 502, 503, 529])
def test_three_failures_walk_the_fallback_chain(tmp_path, status):
    clients = {"nebius": FakeClient([HTTPError(status)] * 3 + [reply("kimi says hi")])}
    rig = Rig(tmp_path, clients)
    res = rig.llm.chat("coder", MSG)
    assert res.model_key == "kimi_k31_pro_nebius" and res.text == "kimi says hi"
    assert len(clients["nebius"].requests) == 4
    primary, fallback = rig.records()
    assert not primary.ok and "3 failures in a row" in primary.error and fallback.ok


def test_timeouts_and_connection_errors_are_retried(tmp_path):
    class APITimeoutError(Exception):
        pass

    class APIConnectionError(Exception):
        pass

    client = FakeClient([APITimeoutError("Request timed out."), APIConnectionError("Connection error."), reply("ok")])
    rig = Rig(tmp_path, {"nebius": client})
    assert rig.llm.chat("coder", MSG).text == "ok" and len(rig.sleeps) == 2


def test_whole_chain_failing_raises_llm_error_with_every_reason(tmp_path):
    clients = {"nebius": FakeClient([HTTPError(500)] * 6), "nvidia": FakeClient([HTTPError(401, "bad key")])}
    rig = Rig(tmp_path, clients)
    with pytest.raises(LLMError) as info:
        rig.llm.chat("coder", MSG)
    message = str(info.value)
    assert NEBIUS in message and "kimi_k31_pro_nebius" in message and "nemotron_super_vl_nvidia" in message
    assert "HTTP 401" in message and len(info.value.attempts) == 3
    assert [r.ok for r in rig.records()] == [False, False, False]


def test_providers_without_a_key_are_skipped(tmp_path):
    clients = {"nvidia": FakeClient([reply("from nvidia")])}
    rig = Rig(tmp_path, clients, env={"NEBIUS_API_KEY": ""})
    res = rig.llm.chat("coder", MSG)
    assert res.model_key == "nemotron_super_vl_nvidia" and res.text == "from nvidia"
    assert "nebius" not in clients, "no client is even built for a provider without a key"
    assert any("NEBIUS_API_KEY is not set" in n for n in rig.notices())


def test_no_keys_at_all_gives_a_helpful_error(tmp_path):
    cfg = load_config(REPO_CONFIG, env={})
    llm = LLM(cfg, client_factory=lambda p, k: FakeClient())
    with pytest.raises(LLMError, match="Add a key to .env"):
        llm.chat("coder", MSG)


def test_strict_mode_never_falls_back(tmp_path):
    client = FakeClient([HTTPError(500)] * 3)
    rig = Rig(tmp_path, {"nebius": client}, strict=True)
    with pytest.raises(LLMError):
        rig.llm.chat("coder", MSG)
    assert len(client.requests) == 3 and "kimi" not in str(rig.records())


def test_overrides_pick_the_model_for_a_role(tmp_path):
    clients = {"anthropic": FakeClient([reply("claude here")])}
    rig = Rig(tmp_path, clients)
    llm = LLM(rig.cfg.with_overrides({"coder": "claude_sonnet"}, strict=True), client_factory=lambda p, k: clients[p.name])
    res = llm.chat("coder", MSG)
    assert res.model_key == "claude_sonnet" and clients["anthropic"].requests[0]["model"] == "claude-sonnet-5-5"


def test_unpriced_model_costs_zero_and_says_so(tmp_path):
    rig = Rig(tmp_path, {"openai": FakeClient([reply("x", tin=1000, tout=1000)])}, env={"OPENAI_API_KEY": "k"})
    res = rig.llm.chat("gpt", MSG)
    assert res.usd == 0.0 and any("no price for gpt" in n for n in rig.notices())


def test_provider_concurrency_is_capped(tmp_path):
    client = FakeClient(delay=0.05)
    rig = Rig(tmp_path, {"nebius": client}, env={"CAAP_MAX_CONCURRENCY": "2"})
    threads = [threading.Thread(target=lambda: rig.llm.chat("coder", MSG)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(client.requests) == 6 and client.peak == 2
    assert len(rig.records()) == 6


def test_chat_validates_its_input(tmp_path):
    rig = Rig(tmp_path, {})
    with pytest.raises(ValueError):
        rig.llm.chat("coder", [])
    from caap.config import ConfigError

    with pytest.raises(ConfigError):
        rig.llm.chat("wizard", MSG)


# --------------------------------------------------------------------------------------------- stub
def test_stub_returns_the_seed_policy(tmp_path, monkeypatch):
    seed = tmp_path / "policies"
    seed.mkdir()
    (seed / "seed_policy.py").write_text('PARAMS = {"a": 1.0}\n\n\ndef run(s):\n    return "done"\n', encoding="utf-8")
    monkeypatch.setattr("caap.llm.policies_dir", lambda: seed)
    rig = Rig(tmp_path, env={"CAAP_CODER": "stub"})
    res = rig.llm.chat("coder", MSG)
    assert res.model_key == "stub" and res.usd == 0.0 and res.tokens_in == 0
    assert res.text.startswith("CHANGES:\n") and "\nLESSONS:\n" in res.text
    assert '```python\nPARAMS = {"a": 1.0}' in res.text and res.text.rstrip().endswith("```")
    assert rig.records()[0].model_key == "stub"


def test_stub_without_a_seed_file_still_returns_a_valid_policy(tmp_path, monkeypatch):
    monkeypatch.setattr("caap.llm.policies_dir", lambda: tmp_path / "nowhere")
    text = stub_policy_reply()
    code = text.split("```python\n", 1)[1].rsplit("```", 1)[0]
    assert check_ast(code, mode="policy") == []


def test_stub_answers_json_requests_and_the_agent_role(tmp_path):
    rig = Rig(tmp_path, env={"CAAP_JUDGE": "stub", "CAAP_AGENT": "stub"})
    schema = {"type": "object", "properties": {"success": {"type": "boolean"}, "reason": {"type": "string"}}}
    verdict = parse_json_block(rig.llm.chat("judge", MSG, purpose="judge", json_schema=schema).text)
    assert verdict == {"success": True, "reason": "stub"}
    assert rig.llm.chat("agent", MSG, purpose="agent").text.startswith("FAIL:")


# --------------------------------------------------------------------------------------- scripted
def test_scripted_llm_replays_in_order_and_records_calls():
    llm = ScriptedLLM(["one", LLMResult("two", 5, 6, 0.5, 0.1, "m"), lambda role, msgs, imgs, purpose: f"{role}/{purpose}"])
    assert llm.chat("coder", MSG).text == "one"
    second = llm.chat("coder", MSG)
    assert second.text == "two" and second.usd == 0.5
    assert llm.chat("judge", MSG, images=[PNG], purpose="judge").text == "judge/judge"
    assert [c["role"] for c in llm.calls] == ["coder", "coder", "judge"] and llm.calls[2]["images"] == [PNG]
    with pytest.raises(LLMError, match="ran out"):
        llm.chat("coder", MSG)


def test_scripted_llm_raises_exceptions_and_can_repeat():
    llm = ScriptedLLM([LLMError("boom"), "after"], repeat_last=True)
    with pytest.raises(LLMError):
        llm.chat("coder", MSG)
    assert llm.chat("coder", MSG).text == "after" and llm.chat("coder", MSG).text == "after"
    res = ScriptedLLM(["x"]).chat("coder", MSG)
    assert (res.usd, res.tokens_in, res.tokens_out) == (0.0, 0, 0)


# ------------------------------------------------------------------------------------ JSON helper
@pytest.mark.parametrize(
    "text, expected",
    [
        ('{"success": true, "reason": "ok"}', {"success": True, "reason": "ok"}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('Here you go: {"a": {"b": [1, 2]}} hope it helps', {"a": {"b": [1, 2]}}),
        ('<think>{"a": 0}</think>{"a": 5}', {"a": 5}),
        ('first {"a": 1} then the final {"a": 2}', {"a": 2}),
        ('{"reason": "has } brace and {", "success": false}', {"reason": "has } brace and {", "success": False}),
        ("[1, 2, 3]", [1, 2, 3]),
        ("noise {not json} and {\"ok\": true}", {"ok": True}),
    ],
)
def test_parse_json_block(text, expected):
    assert parse_json_block(text) == expected


def test_parse_json_block_failure_modes():
    with pytest.raises(JSONParseError):
        parse_json_block("no json here")
    assert parse_json_block("no json here", default=None) is None
    assert parse_json_block("{broken", default={}) == {}
