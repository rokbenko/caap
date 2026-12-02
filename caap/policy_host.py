"""Sandbox host: runs LLM-written code in a separate process and forwards Skills calls to this one.

Parent and child talk newline-delimited JSON over the child's stdin/stdout. The code sees a proxy
`s` whose methods are exactly caap.skills.SKILL_NAMES; anything else is rejected, and the AST
allow-list (caap/sandbox.py) runs before the child is even started. The parent enforces a wall-clock
deadline by killing the child (Windows has no signal.alarm or resource limits).

    host = PolicyHost(timeout_s=40)
    result = host.run_policy(policy_src, skills)           # one-shot, for sim and real trials
    host.start(skills); host.exec_snippet("s.look()"); host.stop()   # persistent, for the agent

Run as `python -m caap.policy_host` this module is the child. Keep its imports light: it starts
once per episode."""

from __future__ import annotations

import dataclasses
import io
import itertools
import json
import linecache
import math
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path
from typing import Any

from caap.sandbox import check_ast, safe_builtins
from caap.skills import SKILL_NAMES
from caap.types import HostResult, PlanResult, SafetyStop

_PLAN_KEY = "__plan__"
_TRACEBACK_LINES = 15


# ----------------------------------------------------------------------------- encoding helpers
def _json_default(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if hasattr(obj, "tolist"):  # numpy arrays and scalars
        return obj.tolist()
    if hasattr(obj, "item"):
        return obj.item()
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    return repr(obj)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, default=_json_default, ensure_ascii=False)


def _encode(value: Any) -> Any:
    """Skill results and arguments -> JSON-safe values (PlanResult is tagged)."""
    if isinstance(value, PlanResult):
        data = dataclasses.asdict(value)
        data[_PLAN_KEY] = True
        return data
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _encode(v) for k, v in value.items()}
    return value


def _decode_parent(value: Any) -> Any:
    """JSON -> Python on the parent side: tagged dicts become PlanResult again."""
    if isinstance(value, dict):
        if value.get(_PLAN_KEY):
            fields = {f.name for f in dataclasses.fields(PlanResult)}
            return PlanResult(**{k: v for k, v in value.items() if k in fields})
        return {k: _decode_parent(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode_parent(v) for v in value]
    return value


class _PlanView:
    """Child-side view of a PlanResult: attribute access, readable str."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.__dict__.update({k: v for k, v in data.items() if k != _PLAN_KEY})
        self.__dict__[_PLAN_KEY] = True

    def __str__(self) -> str:
        return str(PlanResult(**{k: v for k, v in self.__dict__.items() if k != _PLAN_KEY}))

    __repr__ = __str__


def _decode_child(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get(_PLAN_KEY):
            return _PlanView(value)
        return {k: _decode_child(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode_child(v) for v in value]
    return value


def _encode_child(value: Any) -> Any:
    if isinstance(value, _PlanView):
        return dict(value.__dict__)
    if isinstance(value, (list, tuple)):
        return [_encode_child(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _encode_child(v) for k, v in value.items()}
    return value


# ------------------------------------------------------------------------------------ parent side
class PolicyHost:
    def __init__(
        self,
        *,
        timeout_s: float = 40.0,
        cwd: str | Path | None = None,
        python: str | None = None,
    ) -> None:
        from caap.paths import repo_root  # parent only; the child never needs it

        self.timeout_s = timeout_s
        # cwd = this package's root, so `python -m caap.policy_host` imports the same worktree
        self.cwd = Path(cwd) if cwd else repo_root()
        self.python = python or sys.executable
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr: deque[str] = deque(maxlen=200)
        self._skills: Any = None

    # -- public API ------------------------------------------------------------------------
    def run_policy(self, src: str, skills: Any, *, timeout_s: float | None = None) -> HostResult:
        """Check, run one policy to completion in a fresh child, tear it down."""
        errors = check_ast(src, mode="policy")
        if errors:
            return HostResult(ok=False, error="static check failed", traceback_tail="\n".join(errors))
        self.start(skills)
        try:
            return self._execute({"op": "run_policy", "src": src}, timeout_s)
        finally:
            self.stop()

    def start(self, skills: Any) -> None:
        """Spawn the child (persistent mode for the agent baseline)."""
        self.stop()
        self._skills = skills
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        self._lines = queue.Queue()
        self._stderr.clear()
        self._proc = subprocess.Popen(
            [self.python, "-m", "caap.policy_host"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(self.cwd),
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=flags,
        )
        threading.Thread(target=self._pump_stdout, args=(self._proc,), daemon=True).start()
        threading.Thread(target=self._pump_stderr, args=(self._proc,), daemon=True).start()

    def exec_snippet(self, code: str, *, timeout_s: float | None = None) -> HostResult:
        """Run a few statements in the persistent namespace; `returned` is repr of a last expression."""
        errors = check_ast(code, mode="snippet")
        if errors:
            return HostResult(ok=False, error="static check failed", traceback_tail="\n".join(errors))
        if self._proc is None or self._proc.poll() is not None:
            return HostResult(ok=False, error="sandbox is not running; call start(skills)")
        return self._execute({"op": "exec", "src": code}, timeout_s)

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except Exception:
                pass

    def __enter__(self) -> "PolicyHost":
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # -- internals -------------------------------------------------------------------------
    def _pump_stdout(self, proc: subprocess.Popen[str]) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                self._lines.put(line)
        except Exception:
            pass
        self._lines.put(None)

    def _pump_stderr(self, proc: subprocess.Popen[str]) -> None:
        try:
            for line in proc.stderr:  # type: ignore[union-attr]
                self._stderr.append(line.rstrip())
        except Exception:
            pass

    def _send(self, msg: dict[str, Any]) -> bool:
        proc = self._proc
        if proc is None or proc.stdin is None:
            return False
        try:
            proc.stdin.write(_dumps(msg) + "\n")
            proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _execute(self, msg: dict[str, Any], timeout_s: float | None) -> HostResult:
        t0 = time.monotonic()
        deadline = t0 + (timeout_s if timeout_s is not None else self.timeout_s)
        result = HostResult(ok=False)
        if not self._send(msg):
            result.error = "could not talk to the sandbox process" + self._stderr_tail()
            return result
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._kill()
                result.timed_out = True
                result.error = f"timed out after {time.monotonic() - t0:.1f} s"
                break
            try:
                line = self._lines.get(timeout=min(remaining, 0.25))
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None:
                    result.error = "sandbox process exited" + self._stderr_tail()
                    break
                continue
            if line is None:
                result.error = "sandbox process closed its output" + self._stderr_tail()
                break
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue  # stray output that is not protocol
            op = data.get("op")
            if op == "call":
                self._handle_call(data, result)
            elif op == "done":
                result.returned = data.get("returned")
                result.error = data.get("error")
                result.traceback_tail = data.get("traceback", "")
                result.log.extend(data.get("printed", "").splitlines())
                result.ok = bool(data.get("ok")) and not result.safety_stop
                break
        result.wall_s = time.monotonic() - t0
        self._collect_telemetry(result)
        if result.safety_stop:
            result.ok = False
            result.error = result.error or "safety stop"
        return result

    def _handle_call(self, data: dict[str, Any], result: HostResult) -> None:
        name = data.get("name", "")
        reply: dict[str, Any] = {"op": "result", "id": data.get("id")}
        if result.safety_stop:
            reply.update(ok=False, safety=True, error="SafetyStop: the arm is stopped")
        elif name not in SKILL_NAMES:
            reply.update(ok=False, error=f"unknown skill {name!r}")
        else:
            try:
                args = [_decode_parent(a) for a in data.get("args", [])]
                kwargs = {k: _decode_parent(v) for k, v in data.get("kwargs", {}).items()}
                value = getattr(self._skills, name)(*args, **kwargs)
                reply.update(ok=True, value=_encode(value))
            except SafetyStop as exc:
                result.safety_stop = True
                reply.update(ok=False, safety=True, error=f"SafetyStop: {exc}")
            except Exception as exc:  # a skill bug must never hang the child
                reply.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        self._send(reply)

    def _collect_telemetry(self, result: HostResult) -> None:
        tele = getattr(self._skills, "telemetry", None)
        if not callable(tele):
            return
        try:
            data = tele() or {}
        except Exception:
            return
        result.marks = dict(data.get("marks", {}))
        result.log = list(data.get("log", [])) + result.log
        result.refusals = list(data.get("refusals", []))

    def _kill(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    def _stderr_tail(self) -> str:
        if not self._stderr:
            return ""
        return ": " + " | ".join(list(self._stderr)[-3:])


# ------------------------------------------------------------------------------------- child side
class _ChildSafetyStop(RuntimeError):
    """Raised inside the sandbox when the parent reports a safety stop."""


def _child_main() -> None:
    proto_in = sys.stdin
    proto_out = sys.stdout
    sys.stdout = io.StringIO()  # whatever the code prints is captured and never corrupts the protocol
    ids = itertools.count(1)

    def write(msg: dict[str, Any]) -> None:
        proto_out.write(_dumps(msg) + "\n")
        proto_out.flush()

    def rpc(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        call_id = next(ids)
        write(
            {
                "op": "call",
                "id": call_id,
                "name": name,
                "args": [_encode_child(a) for a in args],
                "kwargs": {k: _encode_child(v) for k, v in kwargs.items()},
            }
        )
        line = proto_in.readline()
        if not line:
            os._exit(3)  # the parent is gone
        reply = json.loads(line)
        if not reply.get("ok"):
            if reply.get("safety"):
                raise _ChildSafetyStop(reply.get("error", "SafetyStop"))
            raise RuntimeError(reply.get("error", "skill call failed"))
        return _decode_child(reply.get("value"))

    class Proxy:
        __slots__ = ()

        def __getattr__(self, name: str) -> Any:
            if name not in SKILL_NAMES:
                raise AttributeError(f"unknown skill {name!r}")

            def call(*args: Any, **kwargs: Any) -> Any:
                return rpc(name, args, kwargs)

            call.__name__ = name
            return call

    def restricted_import(name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0) -> Any:
        if name == "math" and level == 0:
            return math
        raise ImportError(f"import of {name!r} is not allowed")

    builtins_ns = safe_builtins()
    builtins_ns["__import__"] = restricted_import
    proxy = Proxy()
    snippet_ns: dict[str, Any] = {"__builtins__": builtins_ns, "math": math, "s": proxy}

    def tail(exc: BaseException) -> str:
        """Only the policy's own frames, with source lines: that is what the LLM needs to repair it."""
        frames = [
            f for f in traceback.extract_tb(exc.__traceback__) if f.filename in ("<policy>", "<snippet>")
        ]
        lines = [f"line {f.lineno}, in {f.name}: {f.line}" for f in frames]
        lines.append(f"{type(exc).__name__}: {exc}")
        return "\n".join(lines[-_TRACEBACK_LINES:])

    def captured() -> str:
        text = sys.stdout.getvalue()  # type: ignore[union-attr]
        sys.stdout = io.StringIO()
        return text

    def register_source(filename: str, src: str) -> None:
        linecache.cache[filename] = (len(src), None, src.splitlines(True), filename)

    def run_policy(src: str) -> dict[str, Any]:
        register_source("<policy>", src)
        ns: dict[str, Any] = {"__builtins__": builtins_ns, "__name__": "policy", "math": math}
        try:
            exec(compile(src, "<policy>", "exec"), ns)
            run = ns.get("run")
            if not callable(run):
                return {"ok": False, "error": "the policy defines no run(s) function"}
            returned = run(proxy)
            return {"ok": True, "returned": "failed: policy returned None" if returned is None else str(returned)}
        except BaseException as exc:  # noqa: BLE001 - report everything, including SystemExit
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "traceback": tail(exc)}

    def run_snippet(src: str) -> dict[str, Any]:
        import ast

        register_source("<snippet>", src)
        try:
            tree = ast.parse(src)
            last = None
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last = ast.Expression(tree.body.pop().value)
            exec(compile(tree, "<snippet>", "exec"), snippet_ns)
            returned = None
            if last is not None:
                value = eval(compile(last, "<snippet>", "eval"), snippet_ns)
                returned = None if value is None else repr(value)[:500]
            return {"ok": True, "returned": returned}
        except BaseException as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "traceback": tail(exc)}

    while True:
        line = proto_in.readline()
        if not line:
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        op = msg.get("op")
        if op == "run_policy":
            outcome = run_policy(msg["src"])
        elif op == "exec":
            outcome = run_snippet(msg["src"])
        else:
            continue
        outcome["op"] = "done"
        outcome["printed"] = captured()
        write(outcome)
        if op == "run_policy":
            return


if __name__ == "__main__":
    _child_main()
