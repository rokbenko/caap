"""PARAMS-only mode: the policy's logic is frozen and the model edits only the PARAMS literal.
This is the spec's fallback when a model cannot write working logic (`caap run --params-only`)."""

from __future__ import annotations

import ast
import pprint
from typing import Any


def _find_params(tree: ast.Module) -> ast.Assign | None:
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "PARAMS" for t in stmt.targets
        ):
            return stmt
    return None


def read_params(src: str) -> dict[str, Any]:
    node = _find_params(ast.parse(src))
    if node is None:
        raise ValueError("the policy has no PARAMS assignment")
    value = ast.literal_eval(node.value)
    if not isinstance(value, dict):
        raise ValueError("PARAMS is not a dict")
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def merge_params(current: dict[str, Any], updates: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply numeric updates to existing keys only. Returns (merged, problems)."""
    merged = dict(current)
    problems: list[str] = []
    for key, new in updates.items():
        if key not in current:
            problems.append(f"unknown parameter {key!r}")
        elif isinstance(current[key], (list, tuple)):
            if isinstance(new, (list, tuple)) and len(new) == len(current[key]) and all(map(_is_number, new)):
                merged[key] = list(new)
            else:
                problems.append(f"{key!r} must be a list of {len(current[key])} numbers")
        elif _is_number(new):
            merged[key] = new
        else:
            problems.append(f"{key!r} must be a number")
    return merged, problems


def apply_params(src: str, updates: dict[str, Any]) -> tuple[str, list[str]]:
    """Rewrite the PARAMS literal of `src` with the numeric `updates`. Returns (new_src, problems);
    nothing but the PARAMS assignment changes."""
    tree = ast.parse(src)
    node = _find_params(tree)
    if node is None:
        raise ValueError("the policy has no PARAMS assignment")
    current = ast.literal_eval(node.value)
    merged, problems = merge_params(current, updates)
    text = "PARAMS = " + pprint.pformat(merged, sort_dicts=False, width=88)
    lines = src.splitlines()
    new_lines = lines[: node.lineno - 1] + text.splitlines() + lines[node.end_lineno :]
    return "\n".join(new_lines) + ("\n" if src.endswith("\n") else ""), problems
