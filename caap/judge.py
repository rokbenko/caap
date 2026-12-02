"""The vision judge: Nemotron 3.5 Super VL looks at the before and after images of a real trial and
says whether the cube ended up in the bowl. It is advisory (the deterministic in-bowl check and the
operator's y/n come first), but its reason goes back to the coder as feedback."""

from __future__ import annotations

from typing import Any, Sequence

from caap.types import LLMClient


def judge_trial(
    llm: LLMClient,
    prompts: Any,
    task_text: str,
    images: Sequence[bytes],
    *,
    role: str = "judge",
) -> tuple[bool | None, str]:
    """Returns (success, reason). success is None when the judge could not be reached or answered
    something unusable: the caller must then rely on the other signals."""
    images = [img for img in images if img]
    if not images:
        return None, "no images to judge"
    # one image is the AFTER picture alone (the caller never sends a BEFORE picture by itself)
    labels = ("BEFORE", "AFTER") if len(images) >= 2 else ("AFTER",)
    messages = [{"role": "user", "content": prompts.judge_prompt(task_text, labels=labels)}]
    try:
        result = llm.chat(
            role,
            messages,
            images=images,
            purpose="judge",
            json_schema=getattr(prompts, "JUDGE_SCHEMA", None),
            max_tokens=800,
        )
    except Exception as exc:  # the judge is advisory: never let it stop a run
        return None, f"judge unavailable: {type(exc).__name__}"
    try:
        from caap.llm import parse_json_block

        data = parse_json_block(result.text)
        return bool(data["success"]), str(data.get("reason", ""))[:300]
    except Exception:
        return None, "judge answer was not valid JSON"
