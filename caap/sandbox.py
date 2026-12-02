"""Static allow-list for LLM-written code. LLM output is untrusted whatever the provider.

On Windows there is no resource limit and no signal.alarm, so this check is the real defence; the
subprocess host (caap/policy_host.py) adds process isolation and a hard kill on timeout.

Two modes:
  policy   a whole policy file: PARAMS (numbers only) and `def run(s)`; nothing else at module level
  snippet  a few skill calls from the live-agent baseline; statements allowed at module level
"""

from __future__ import annotations

import ast
import builtins
from typing import Any, Literal

from caap.skills import SKILL_NAMES

MAX_SOURCE_CHARS = 20_000
ALLOWED_IMPORTS = frozenset({"math"})

SAFE_BUILTIN_NAMES: tuple[str, ...] = (
    "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "float", "int", "isinstance",
    "len", "list", "max", "min", "pow", "print", "range", "reversed", "round", "set", "sorted",
    "str", "sum", "tuple", "zip",
    # exceptions, so `try/except` works
    "Exception", "ArithmeticError", "ValueError", "RuntimeError", "ZeroDivisionError",
    "TypeError", "KeyError", "IndexError", "AttributeError", "StopIteration",
)  # fmt: skip

# Names an LLM tends to reach for; rejected early with a precise message so it can repair.
FORBIDDEN_NAMES = frozenset(
    {
        "eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "delattr",
        "globals", "locals", "vars", "dir", "input", "breakpoint", "help", "type", "object",
        "super", "memoryview", "bytearray", "bytes", "exit", "quit", "os", "sys", "subprocess",
        "socket", "importlib", "builtins",
    }
)  # fmt: skip

_FORBIDDEN_NODES: dict[type, str] = {
    ast.While: "`while` loops are not allowed; use `for _ in range(n)` with a fixed bound",
    ast.AsyncFor: "async code is not allowed",
    ast.AsyncFunctionDef: "async code is not allowed",
    ast.AsyncWith: "async code is not allowed",
    ast.Await: "async code is not allowed",
    ast.Yield: "generators are not allowed",
    ast.YieldFrom: "generators are not allowed",
    ast.ClassDef: "classes are not allowed",
    ast.Global: "`global` is not allowed",
    ast.Nonlocal: "`nonlocal` is not allowed",
    ast.With: "`with` is not allowed",
    ast.TryStar: "`except*` is not allowed",
    ast.Match: "`match` is not allowed",
}

Mode = Literal["policy", "snippet"]


def safe_builtins() -> dict[str, Any]:
    """The only builtins the sandboxed code sees (plus a restricted __import__ added by the host)."""
    return {name: getattr(builtins, name) for name in SAFE_BUILTIN_NAMES}


def check_ast(src: str, mode: Mode = "policy") -> list[str]:
    """Return a list of human-readable problems ("line 12: ..."), empty when the code is acceptable.

    The messages are fed back to the LLM, so they say how to repair."""
    if len(src) > MAX_SOURCE_CHARS:
        return [f"source is {len(src)} characters; the limit is {MAX_SOURCE_CHARS}"]
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return [f"line {exc.lineno}: syntax error: {exc.msg}"]
    checker = _Checker()
    checker.visit(tree)
    if mode == "policy":
        checker.check_policy_shape(tree)
    return checker.errors


class _Checker(ast.NodeVisitor):
    def __init__(self) -> None:
        self.errors: list[str] = []

    def err(self, node: ast.AST, msg: str) -> None:
        self.errors.append(f"line {getattr(node, 'lineno', '?')}: {msg}")

    # -- generic walk ----------------------------------------------------------------------
    def generic_visit(self, node: ast.AST) -> None:
        msg = _FORBIDDEN_NODES.get(type(node))
        if msg:
            self.err(node, msg)
        super().generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name not in ALLOWED_IMPORTS:
                self.err(node, f"`import {alias.name}` is not allowed (only `import math`)")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level or node.module not in ALLOWED_IMPORTS:
            self.err(node, f"`from {node.module} import ...` is not allowed (only math)")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr.startswith("_"):
            self.err(node, f"attribute `{node.attr}` is not allowed (no underscore names)")
        if node.attr in ("format", "format_map"):
            # str.format can read dunder attributes through its format string, which the AST cannot see
            self.err(node, f"`.{node.attr}()` is not allowed; use an f-string instead")
        value = node.value
        if isinstance(value, ast.Name) and value.id == "s" and node.attr not in SKILL_NAMES:
            self.err(node, f"`s.{node.attr}` is not a skill; use only: {', '.join(SKILL_NAMES)}")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith("__") or node.id in FORBIDDEN_NAMES:
            self.err(node, f"name `{node.id}` is not allowed")

    def visit_BinOp(self, node: ast.BinOp) -> None:
        # cheap guards against single operations that can hang or exhaust memory
        right = node.right
        if isinstance(node.op, ast.Pow) and isinstance(right, ast.Constant):
            if isinstance(right.value, (int, float)) and right.value > 64:
                self.err(node, "exponent is too large")
        if isinstance(node.op, ast.Mult):
            for seq, num in ((node.left, node.right), (node.right, node.left)):
                if isinstance(seq, (ast.List, ast.Tuple, ast.Constant)) and isinstance(
                    num, ast.Constant
                ):
                    if isinstance(num.value, int) and num.value > 10_000:
                        if not (isinstance(seq, ast.Constant) and isinstance(seq.value, (int, float))):
                            self.err(node, "sequence repeat is too large")
        self.generic_visit(node)

    # -- policy file shape -----------------------------------------------------------------
    def check_policy_shape(self, tree: ast.Module) -> None:
        has_params = False
        run_def: ast.FunctionDef | None = None
        for stmt in tree.body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(stmt, ast.FunctionDef):
                if stmt.name == "run":
                    run_def = stmt
                continue
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
                continue  # docstring
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                names = [t.id for t in targets if isinstance(t, ast.Name)]
                if "PARAMS" in names:
                    has_params = True
                    self._check_params(stmt)
                else:
                    self._check_module_constant(stmt)
                continue
            self.err(
                stmt,
                "only imports, constant assignments and function definitions are allowed at "
                "module level",
            )
        if not has_params:
            self.errors.append("missing `PARAMS = {...}` (a dict of numbers) at module level")
        if run_def is None:
            self.errors.append("missing `def run(s):` at module level")
        else:
            args = run_def.args
            if len(args.args) != 1 or args.vararg or args.kwonlyargs or args.defaults:
                self.err(run_def, "`run` must take exactly one argument: `def run(s):`")

    def _check_params(self, stmt: ast.Assign | ast.AnnAssign) -> None:
        value = stmt.value
        try:
            data = ast.literal_eval(value) if value is not None else None
        except (ValueError, SyntaxError):
            self.err(stmt, "PARAMS must be a literal dict of numbers (no calls or expressions)")
            return
        if not isinstance(data, dict) or not _numbers_only(data):
            self.err(stmt, "PARAMS must be a dict whose values are numbers (or lists of numbers)")

    def _check_module_constant(self, stmt: ast.Assign | ast.AnnAssign) -> None:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Call):
                func = node.func
                ok = (
                    isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "math"
                )
                if not ok:
                    self.err(node, "module-level constants may only call math functions")
                    return


def _numbers_only(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, dict):
        return all(isinstance(k, str) and _numbers_only(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return all(_numbers_only(v) for v in value)
    return False
