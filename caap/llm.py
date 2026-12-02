"""The LLM layer: one thin adapter over the OpenAI-compatible Chat Completions API.

    llm = LLM(cfg, run_dir=run_dir, bus=bus)
    res = llm.chat("coder", messages, images=[png], purpose="code")      # -> caap.types.LLMResult

What it does for every call: resolves the role to a model (flag > CAAP_<ROLE> > yaml), builds the
request from the registry (images only for vision models, reasoning effort only when the model
declares it, temperature only when allowed, response_format only when supported), retries 429/5xx
with exponential backoff, walks the fallback chain after three failures in a row, strips think
tags, retries once on an empty reply, prices the call, appends an LLMRecord to llm.jsonl and
publishes LLMCall events. Library code never prints.

`provider: stub` answers with policies/seed_policy.py (offline rehearsal and tests).
`ScriptedLLM` replays canned replies for unit tests."""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from caap.config import DEFAULT_TEMPERATURE, Config, ModelSpec, ProviderSpec, load_config
from caap.events import EventBus, LLMCall, Notice
from caap.paths import policies_dir
from caap.records import LLMRecord, append_jsonl
from caap.types import LLMResult

REQUEST_TIMEOUT_S = 120.0
HIGH_EFFORT_TIMEOUT_S = 300.0  # reasoning "high" can think for minutes on some hosts
MAX_ATTEMPTS = 3  # consecutive failures on one model before the fallback chain is walked
PATIENT_ATTEMPTS = 6  # what a run uses: a shared endpoint answers "529 overloaded" in waves, and waiting beats failing
BACKOFF_BASE_S = 2.0
BACKOFF_MAX_S = 30.0
MAX_TOKENS_CAP = 64000  # the ceiling when an empty "length" reply is retried with a bigger budget

_MISSING: Any = object()


class LLMError(RuntimeError):
    """Every model in the chain failed (or none had a key). The CLI reports exit code 4."""

    def __init__(self, message: str, attempts: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.attempts = list(attempts)


class _ModelFailed(Exception):
    """Internal: this model gave up; the next one in the chain may still answer."""

    def __init__(self, reason: str, usage: "_Usage | None" = None, latency_s: float = 0.0) -> None:
        super().__init__(reason)
        self.reason = reason
        self.usage = usage or _Usage()
        self.latency_s = latency_s


# ---------------------------------------------------------------------------------------- text helpers
_THINK_BLOCK = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"<think(?:ing)?>", re.IGNORECASE)
_THINK_CLOSE = re.compile(r"</think(?:ing)?>", re.IGNORECASE)


def strip_think(text: str) -> str:
    """Remove <think>...</think> blocks, an unterminated opening block (the reply was cut off while
    thinking) and anything before a stray closing tag (the chat template opened the block)."""
    text = _THINK_BLOCK.sub("", text or "")
    opened = _THINK_OPEN.search(text)
    if opened:
        text = text[: opened.start()]
    closes = list(_THINK_CLOSE.finditer(text))
    if closes:
        text = text[closes[-1].end() :]
    return text.strip()


class JSONParseError(ValueError):
    """No JSON value could be recovered from a model reply."""


def parse_json_block(text: str, default: Any = _MISSING) -> Any:
    """Recover a JSON value from a model reply: bare JSON, a fenced block, or JSON inside prose.
    When several candidates parse, the last one wins (the answer comes after the reasoning).
    Raises JSONParseError, or returns `default` when one is given."""
    body = strip_think(text)
    candidates: list[str] = [body]
    candidates += re.findall(r"```(?:json|JSON)?\s*\n?(.*?)```", body, re.DOTALL)
    candidates += _balanced_spans(body)
    for candidate in reversed(candidates):  # spans from the end of the reply first, the whole body last
        try:
            return json.loads(candidate.strip())
        except (json.JSONDecodeError, ValueError):
            continue
    if default is not _MISSING:
        return default
    raise JSONParseError(f"no JSON found in the reply: {body[:200]!r}")


def _balanced_spans(text: str) -> list[str]:
    """Top-level {...} and [...] spans, respecting string literals."""
    spans: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] in "{[":
            end = _match_close(text, i)
            if end is not None:
                spans.append(text[i : end + 1])
                i = end + 1
                continue
        i += 1
    return spans


def _match_close(text: str, start: int) -> int | None:
    pairs = {"{": "}", "[": "]"}
    stack = [pairs[text[start]]]
    in_string = False
    escaped = False
    for j in range(start + 1, len(text)):
        ch = text[j]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in pairs:
            stack.append(pairs[ch])
        elif ch in "}]":
            if not stack or ch != stack.pop():
                return None
            if not stack:
                return j
    return None


# --------------------------------------------------------------------------------------- image helpers
def detect_mime(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"GIF8":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def encode_png(frame: Any) -> bytes:
    """uint8 HxW, HxWx3 or HxWx4 array -> PNG bytes, with numpy and zlib only."""
    import struct
    import zlib

    import numpy as np

    arr = np.asarray(frame)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        arr = arr[:, :, None]
    height, width, channels = arr.shape
    color_type = {1: 0, 3: 2, 4: 6}.get(channels)
    if color_type is None:
        raise ValueError(f"cannot encode an image with {channels} channels")
    rows = np.zeros((height, 1 + width * channels), dtype=np.uint8)  # filter byte 0 per row
    rows[:, 1:] = arr.reshape(height, width * channels)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows.tobytes(), 6))
        + chunk(b"IEND", b"")
    )


def encode_image(frame: Any, max_side: int = 768) -> bytes:
    """An RGB frame from a backend -> bytes a vision model accepts: JPEG when OpenCV is installed
    (small), otherwise PNG; frames larger than `max_side` are shrunk first."""
    import numpy as np

    arr = np.asarray(frame)
    step = max(1, -(-max(arr.shape[:2]) // max_side))
    try:
        import cv2  # optional: the `real` extra

        if step > 1:
            arr = cv2.resize(arr, (arr.shape[1] // step, arr.shape[0] // step), interpolation=cv2.INTER_AREA)
        bgr = arr[:, :, ::-1] if arr.ndim == 3 and arr.shape[2] == 3 else arr
        ok, buf = cv2.imencode(".jpg", np.ascontiguousarray(bgr), [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if ok:
            return bytes(buf)
    except ImportError:
        pass
    return encode_png(arr[::step, ::step])


def _image_part(image: Any) -> dict[str, Any]:
    data = image if isinstance(image, (bytes, bytearray)) else encode_image(image)
    url = f"data:{detect_mime(bytes(data))};base64,{base64.b64encode(bytes(data)).decode('ascii')}"
    return {"type": "image_url", "image_url": {"url": url}}


def _with_text(messages: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """Append `text` to the last user message (or add one)."""
    out = [dict(m) for m in messages]
    for msg in reversed(out):
        if msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, list):
                msg["content"] = [*content, {"type": "text", "text": text}]
            else:
                msg["content"] = f"{content}\n\n{text}" if content else text
            return out
    out.append({"role": "user", "content": text})
    return out


def _with_images(messages: list[dict[str, Any]], images: Sequence[Any]) -> list[dict[str, Any]]:
    out = [dict(m) for m in messages]
    parts = [_image_part(img) for img in images]
    for msg in reversed(out):
        if msg.get("role") == "user":
            content = msg.get("content")
            head = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            msg["content"] = [*head, *parts]
            return out
    out.append({"role": "user", "content": parts})
    return out


# ------------------------------------------------------------------------------------- response parsing
def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass
class _Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    reasoning: int = 0
    cached: int = 0

    def add(self, other: "_Usage") -> None:
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.reasoning += other.reasoning
        self.cached += other.cached


def _parse_usage(resp: Any) -> _Usage:
    usage = _get(resp, "usage")
    if usage is None:
        return _Usage()

    def number(value: Any) -> int:
        return int(value) if isinstance(value, (int, float)) else 0

    out_details = _get(usage, "completion_tokens_details")
    in_details = _get(usage, "prompt_tokens_details")
    reasoning = number(_get(out_details, "reasoning_tokens")) or number(_get(usage, "reasoning_tokens"))
    cached = number(_get(in_details, "cached_tokens")) or number(_get(usage, "cached_tokens"))
    return _Usage(
        tokens_in=number(_get(usage, "prompt_tokens")) or number(_get(usage, "input_tokens")),
        tokens_out=number(_get(usage, "completion_tokens")) or number(_get(usage, "output_tokens")),
        reasoning=reasoning,
        cached=cached,
    )


def _reply_text(resp: Any) -> tuple[str, str | None]:
    """(text without think tags, finish_reason). `reasoning_content` is deliberately ignored."""
    choices = _get(resp, "choices") or []
    if not choices:
        return "", None
    choice = choices[0]
    message = _get(choice, "message")
    content = _get(message, "content")
    if isinstance(content, list):
        content = "".join(str(_get(p, "text", "") or "") for p in content)
    return strip_think(str(content or "")), _get(choice, "finish_reason")


def _cost(spec: ModelSpec, usage: _Usage) -> float:
    if not spec.priced:
        return 0.0
    cached = min(usage.cached, usage.tokens_in) if spec.price_cached_in is not None else 0
    fresh = usage.tokens_in - cached
    total = fresh * spec.price_in + cached * (spec.price_cached_in or 0.0) + usage.tokens_out * spec.price_out
    return total / 1_000_000


# ------------------------------------------------------------------------------------- error handling
def _status(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = getattr(getattr(exc, "response", None), "status_code", None)
    return status if isinstance(status, int) else None


def _is_retryable(exc: BaseException) -> bool:
    status = _status(exc)
    if status is not None:
        return status in (408, 409, 425, 429) or status >= 500
    name = type(exc).__name__
    return isinstance(exc, (TimeoutError, ConnectionError)) or "Timeout" in name or "Connection" in name


def _error_text(exc: BaseException) -> str:
    body = getattr(exc, "body", None)
    extra = ""
    if body:
        try:
            extra = json.dumps(body, default=str) if not isinstance(body, str) else body
        except (TypeError, ValueError):
            extra = str(body)
    return f"{exc} {extra}".strip()


def _describe_error(exc: BaseException) -> str:
    status = _status(exc)
    text = " ".join(_error_text(exc).split())
    prefix = f"HTTP {status}: " if status else f"{type(exc).__name__}: "
    return (prefix + text)[:300]


def _retry_after(exc: BaseException) -> float | None:
    headers = getattr(getattr(exc, "response", None), "headers", None)
    try:
        value = headers.get("retry-after") if headers is not None else None
        return min(BACKOFF_MAX_S, max(0.0, float(value))) if value is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


@dataclass
class _Request:
    """One request's arguments, repaired in place when a provider rejects a parameter."""

    kwargs: dict[str, Any]
    json_schema: dict[str, Any] | None = None
    dropped: set[str] = field(default_factory=set)

    def repair(self, exc: BaseException) -> bool:
        """After an HTTP 400 that names a parameter we sent, remove or rename it, once each.
        Returns True when the request changed and is worth sending again."""
        if _status(exc) != 400:
            return False
        text = _error_text(exc).lower()
        extra = self.kwargs.get("extra_body") or {}
        for param in list(extra):
            if param.lower() in text and f"extra:{param}" not in self.dropped:
                self.dropped.add(f"extra:{param}")
                extra.pop(param)
                if not extra:
                    self.kwargs.pop("extra_body", None)
                return True
        if "temperature" in self.kwargs and "temperature" in text and "temperature" not in self.dropped:
            self.dropped.add("temperature")
            self.kwargs.pop("temperature")
            return True
        if "response_format" in self.kwargs and ("response_format" in text or "json_schema" in text):
            if "response_format" not in self.dropped:
                self.dropped.add("response_format")
                self.kwargs.pop("response_format")
                if self.json_schema is not None:
                    self.kwargs["messages"] = _with_text(self.kwargs["messages"], _schema_instruction(self.json_schema))
                return True
        if "max_tokens" in self.kwargs and "max_tokens" in text and "max_completion_tokens" in text:
            if "max_tokens" not in self.dropped:
                self.dropped.add("max_tokens")
                self.kwargs["max_completion_tokens"] = self.kwargs.pop("max_tokens")
                return True
        return False

    def token_key(self) -> str:
        return "max_completion_tokens" if "max_completion_tokens" in self.kwargs else "max_tokens"


def _schema_instruction(schema: Mapping[str, Any]) -> str:
    return (
        "Reply with ONLY one JSON object that matches this JSON Schema. No prose, no code fence.\n"
        + json.dumps(schema, separators=(",", ":"))
    )


# ------------------------------------------------------------------------------------------- limiter
_SEMAPHORES: dict[tuple[str, int], threading.BoundedSemaphore] = {}
_SEMAPHORES_LOCK = threading.Lock()


def _provider_semaphore(provider: str, limit: int) -> threading.BoundedSemaphore:
    """One semaphore per (provider, limit) for the whole process, so parallel LLM objects
    (bench workers) share the same cap on concurrent requests."""
    with _SEMAPHORES_LOCK:
        sem = _SEMAPHORES.get((provider, limit))
        if sem is None:
            sem = _SEMAPHORES[(provider, limit)] = threading.BoundedSemaphore(limit)
        return sem


def _default_client_factory(provider: ProviderSpec, api_key: str) -> Any:
    from openai import OpenAI

    if not provider.base_url:
        raise LLMError(f"provider {provider.name!r} has no base_url in models.yaml")
    return OpenAI(base_url=provider.base_url, api_key=api_key or "EMPTY", timeout=REQUEST_TIMEOUT_S, max_retries=0)


# --------------------------------------------------------------------------------------------- stub
_TINY_POLICY = '''import math

PARAMS = {"hover_z": 0.08}


def run(s):
    s.mark("home")
    s.go_home()
    return "failed: the stub model has no seed policy to return"
'''


def stub_policy_reply() -> str:
    """What the stub model says: CHANGES and LESSONS lines, then policies/seed_policy.py."""
    path = policies_dir() / "seed_policy.py"
    try:
        code = path.read_text(encoding="utf-8")
        source = "policies/seed_policy.py"
    except OSError:
        code, source = _TINY_POLICY, "a tiny built-in policy (policies/seed_policy.py is missing)"
    return (
        "CHANGES:\n"
        f"- stub model: returned {source} unchanged\n"
        "LESSONS:\n"
        "- stub model: no lessons, this run is offline\n\n"
        f"```python\n{code.rstrip()}\n```\n"
    )


def _example_for_schema(schema: Mapping[str, Any]) -> Any:
    """The smallest value that satisfies a simple JSON Schema (used by the stub judge)."""
    kind = schema.get("type")
    if kind == "object":
        props = schema.get("properties") or {}
        return {k: _example_for_schema(v) for k, v in props.items()}
    if kind == "array":
        return []
    if kind == "boolean":
        return True
    if kind in ("number", "integer"):
        return 0
    return "stub"


# ------------------------------------------------------------------------------------------------ LLM
class LLM:
    """caap.types.LLMClient backed by the model registry. Thread-safe: share one per run."""

    def __init__(
        self,
        config: Config | None = None,
        run_dir: str | Path | None = None,
        bus: EventBus | None = None,
        *,
        client_factory: Callable[[ProviderSpec, str], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int = MAX_ATTEMPTS,
        backoff_s: float = BACKOFF_BASE_S,
        timeout_s: float = REQUEST_TIMEOUT_S,
    ) -> None:
        self.cfg = config or load_config()
        self.run_dir = Path(run_dir) if run_dir else None
        self.bus = bus
        self.run_id = self.run_dir.name if self.run_dir else ""
        self._client_factory = client_factory or _default_client_factory
        self._sleep = sleep
        self.max_attempts = max(1, max_attempts)
        self.backoff_s = backoff_s
        self.timeout_s = timeout_s
        self._clients: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._calls = 0
        self._failed_calls = 0
        self._tokens_in = 0
        self._tokens_out = 0
        self._usd = 0.0
        self._warned_unpriced: set[str] = set()

    # -- running totals (the orchestrator checks its dollar budget against these) -----------
    @property
    def usd_total(self) -> float:
        return self._usd

    def totals(self) -> dict[str, Any]:
        with self._lock:
            return {
                "calls": self._calls,
                "failed": self._failed_calls,
                "tokens_in": self._tokens_in,
                "tokens_out": self._tokens_out,
                "usd": self._usd,
            }

    # -- the one public method ---------------------------------------------------------------
    def chat(
        self,
        role: str,
        messages: list[dict[str, Any]],
        images: Sequence[Any] = (),
        purpose: str = "code",
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        if not messages:
            raise ValueError("chat() needs at least one message")
        primary = self.cfg.resolve_role(role)
        chain = [primary]
        if not self.cfg.strict:
            chain += [k for k in self.cfg.fallback_chain() if k != primary]
        problems: list[str] = []
        for index, key in enumerate(chain):
            spec = self.cfg.model(key)
            if not self.cfg.has_key(spec.provider):
                env_name = self.cfg.provider(spec.provider).key_env
                problems.append(f"{key}: no API key ({env_name} is not set)")
                if index == 0:
                    self._notice("warn", f"{key}: {env_name} is not set; trying the fallback chain")
                continue
            try:
                return self._call_model(key, spec, role, messages, images, purpose, json_schema, max_tokens)
            except _ModelFailed as failed:
                problems.append(f"{key}: {failed.reason}")
                if index + 1 < len(chain):
                    self._notice("warn", f"{key} failed ({failed.reason}); trying the next model")
        hint = ""
        if all("no API key" in p for p in problems):
            hint = " Add a key to .env (see .env.example) or set CAAP_CODER=stub for an offline run."
        raise LLMError("no model answered: " + "; ".join(problems) + hint, problems)

    # -- one model: retries, repairs, empty-reply retry --------------------------------------
    def _call_model(
        self,
        key: str,
        spec: ModelSpec,
        role: str,
        messages: list[dict[str, Any]],
        images: Sequence[Any],
        purpose: str,
        json_schema: dict[str, Any] | None,
        max_tokens: int | None,
    ) -> LLMResult:
        self._publish(LLMCall(role=role, model=key, status="started", purpose=purpose))
        started = time.perf_counter()
        try:
            if spec.provider == "stub":
                result = self._stub_call(spec, key, messages, purpose, json_schema, started)
            else:
                result = self._remote_call(spec, key, messages, images, purpose, json_schema, max_tokens)
        except _ModelFailed as failed:
            self._record(role, spec, key, purpose, failed.usage, 0.0, failed.latency_s, ok=False, error=failed.reason)
            self._publish(
                LLMCall(
                    role=role, model=key, status="failed", purpose=purpose, latency_s=failed.latency_s,
                    tokens_in=failed.usage.tokens_in, tokens_out=failed.usage.tokens_out, error=failed.reason,
                )  # fmt: skip
            )
            raise
        self._record(
            role, spec, key, purpose,
            _Usage(result.tokens_in, result.tokens_out, result.reasoning_tokens),
            result.usd, result.latency_s, ok=True, error=None,
        )  # fmt: skip
        self._publish(
            LLMCall(
                role=role, model=key, status="finished", purpose=purpose, latency_s=result.latency_s,
                tokens_in=result.tokens_in, tokens_out=result.tokens_out, usd=result.usd,
            )  # fmt: skip
        )
        return result

    def _stub_call(
        self,
        spec: ModelSpec,
        key: str,
        messages: list[dict[str, Any]],
        purpose: str,
        json_schema: dict[str, Any] | None,
        started: float,
    ) -> LLMResult:
        if json_schema is not None:
            text = json.dumps(_example_for_schema(json_schema))
        elif purpose in ("agent", "supervisor"):
            text = "FAIL: the stub model cannot control the arm"
        else:
            text = stub_policy_reply()
        return LLMResult(
            text=text, tokens_in=0, tokens_out=0, usd=0.0, latency_s=time.perf_counter() - started,
            model_key=key, model_id=spec.id, reasoning_tokens=0, finish_reason="stop",
        )  # fmt: skip

    def _remote_call(
        self,
        spec: ModelSpec,
        key: str,
        messages: list[dict[str, Any]],
        images: Sequence[Any],
        purpose: str,
        json_schema: dict[str, Any] | None,
        max_tokens: int | None,
    ) -> LLMResult:
        request = self._build_request(spec, messages, images, purpose, json_schema, max_tokens)
        client = self._client(spec.provider)
        semaphore = _provider_semaphore(spec.provider, self.cfg.max_concurrency)
        usage = _Usage()
        latency = 0.0
        failures = 0
        empties = 0
        while True:
            attempt_start = time.perf_counter()
            try:
                with semaphore:
                    attempt_start = time.perf_counter()
                    resp = client.chat.completions.create(**request.kwargs)
            except Exception as exc:  # noqa: BLE001 - classified below, never swallowed silently
                latency += time.perf_counter() - attempt_start
                if request.repair(exc):
                    self._notice("info", f"{key}: provider rejected a parameter; retrying without it")
                    continue
                if not _is_retryable(exc):
                    raise _ModelFailed(_describe_error(exc), usage, latency) from exc
                failures += 1
                if failures >= self.max_attempts:
                    raise _ModelFailed(f"{failures} failures in a row, last: {_describe_error(exc)}", usage, latency) from exc
                delay = _retry_after(exc) or min(BACKOFF_MAX_S, self.backoff_s * 2 ** (failures - 1))
                self._notice("warn", f"{key}: {_describe_error(exc)}; retrying in {delay:.0f} s ({failures}/{self.max_attempts})")
                self._sleep(delay)
                latency += delay
                continue
            latency += time.perf_counter() - attempt_start
            usage.add(_parse_usage(resp))
            text, finish = _reply_text(resp)
            if text:
                return LLMResult(
                    text=text, tokens_in=usage.tokens_in, tokens_out=usage.tokens_out,
                    usd=self._price(spec, key, usage), latency_s=latency, model_key=key, model_id=spec.id,
                    reasoning_tokens=usage.reasoning, finish_reason=finish,
                )  # fmt: skip
            empties += 1
            if empties > 1:
                raise _ModelFailed(f"empty reply twice (finish_reason={finish})", usage, latency)
            if finish == "length":  # reasoning ate the whole budget: ask again with more room
                token_key = request.token_key()
                request.kwargs[token_key] = min(int(request.kwargs[token_key]) * 2, MAX_TOKENS_CAP)
            self._notice("warn", f"{key}: empty reply (finish_reason={finish}); asking once more")

    def _build_request(
        self,
        spec: ModelSpec,
        messages: list[dict[str, Any]],
        images: Sequence[Any],
        purpose: str,
        json_schema: dict[str, Any] | None,
        max_tokens: int | None,
    ) -> _Request:
        msgs = [dict(m) for m in messages]
        if images:
            if spec.vision:
                msgs = _with_images(msgs, images)
            else:
                msgs = _with_text(
                    msgs,
                    f"[Note: {len(images)} image(s) were attached but this model cannot read images, "
                    "so they were dropped. Say so if your answer depends on them.]",
                )
        kwargs: dict[str, Any] = {
            "model": spec.id,
            "messages": msgs,
            "max_tokens": int(max_tokens) if max_tokens else spec.max_tokens_default,
            "timeout": self.timeout_s,
        }
        if spec.send_temperature:
            kwargs["temperature"] = float(self.cfg.defaults.get("temperature", DEFAULT_TEMPERATURE))
        reasoning = spec.reasoning_for(purpose)
        if reasoning:
            param, value = reasoning
            kwargs["extra_body"] = {param: value}
            if value.lower() == "high":
                kwargs["timeout"] = max(self.timeout_s, HIGH_EFFORT_TIMEOUT_S)
        if json_schema is not None:
            if spec.json_schema:
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "reply", "schema": json_schema, "strict": True},
                }
            else:
                kwargs["messages"] = _with_text(kwargs["messages"], _schema_instruction(json_schema))
        return _Request(kwargs, json_schema)

    def _client(self, provider: str) -> Any:
        if not self.cfg.may_call(provider):  # the last gate before anything could leave this machine
            raise LLMError(f"CAAP_ONLY_MODEL={self.cfg.only_model} is set: {provider} is never contacted")
        with self._lock:
            client = self._clients.get(provider)
            if client is None:
                client = self._client_factory(self.cfg.provider(provider), self.cfg.api_key(provider) or "EMPTY")
                self._clients[provider] = client
            return client

    # -- bookkeeping ---------------------------------------------------------------------------
    def _price(self, spec: ModelSpec, key: str, usage: _Usage) -> float:
        if not spec.priced and key not in self._warned_unpriced:
            self._warned_unpriced.add(key)
            self._notice("warn", f"no price for {key} in models.yaml: its cost is counted as $0")
        return _cost(spec, usage)

    def _record(
        self, role: str, spec: ModelSpec, key: str, purpose: str, usage: _Usage,
        usd: float, latency: float, *, ok: bool, error: str | None,
    ) -> None:  # fmt: skip
        with self._lock:
            self._calls += 1
            self._failed_calls += 0 if ok else 1
            self._tokens_in += usage.tokens_in
            self._tokens_out += usage.tokens_out
            self._usd += usd
            if self.run_dir is not None:
                append_jsonl(
                    self.run_dir / "llm.jsonl",
                    LLMRecord(
                        ts=time.time(), run_id=self.run_id, role=role, model_key=key, model_id=spec.id,
                        purpose=purpose, tokens_in=usage.tokens_in, tokens_out=usage.tokens_out, usd=usd,
                        latency_s=latency, reasoning_tokens=usage.reasoning, ok=ok, error=error,
                    ),
                )  # fmt: skip

    def _publish(self, event: Any) -> None:
        if self.bus is not None:
            self.bus.publish(event)

    def _notice(self, level: str, message: str) -> None:
        self._publish(Notice(level=level, message=message))  # type: ignore[arg-type]


# ------------------------------------------------------------------------------------------ scripted
class ScriptedLLM:
    """An LLMClient for tests: replies from a list, in order. Zero cost, no network.

    Each item is a string, an LLMResult, an exception (raised), or a callable
    `fn(role, messages, images, purpose) -> str | LLMResult`. Every call is kept in `.calls`."""

    def __init__(
        self,
        responses: Sequence[Any],
        *,
        model_key: str = "scripted",
        repeat_last: bool = False,
        latency_s: float = 0.0,
    ) -> None:
        self._responses = list(responses)
        self.model_key = model_key
        self.repeat_last = repeat_last
        self.latency_s = latency_s
        self.calls: list[dict[str, Any]] = []
        self.usd_total = 0.0
        self._lock = threading.Lock()

    def chat(
        self,
        role: str,
        messages: list[dict[str, Any]],
        images: Sequence[Any] = (),
        purpose: str = "code",
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        with self._lock:
            self.calls.append(
                {
                    "role": role, "messages": messages, "images": list(images), "purpose": purpose,
                    "json_schema": json_schema, "max_tokens": max_tokens,
                }  # fmt: skip
            )
            index = len(self.calls) - 1
            if index >= len(self._responses):
                if not (self.repeat_last and self._responses):
                    raise LLMError(f"ScriptedLLM ran out of replies at call {index + 1}")
                index = len(self._responses) - 1
            item = self._responses[index]
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(role, messages, list(images), purpose)
        if isinstance(item, LLMResult):
            return item
        return LLMResult(
            text=str(item), tokens_in=0, tokens_out=0, usd=0.0, latency_s=self.latency_s,
            model_key=self.model_key, model_id=self.model_key, finish_reason="stop",
        )  # fmt: skip
