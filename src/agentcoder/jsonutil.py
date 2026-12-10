"""Robust helpers for reading JSON out of LLM responses."""

from __future__ import annotations

import json
import re
from typing import Any

_THINK = re.compile(r"<think>.*?</think>\s*", re.S | re.I)
_FENCE = re.compile(r"```(?:json|JSON)?[ \t]*\n(.*?)```", re.S)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def strip_thinking(text: str) -> str:
    """Remove ``<think>…</think>`` reasoning blocks some local models emit."""
    if not text:
        return ""
    text = _THINK.sub("", text)
    lowered = text.lower()
    if "</think>" in lowered and "<think>" not in lowered:
        text = text[lowered.rindex("</think>") + len("</think>") :]
    return text


def _balanced_block(text: str, start: int) -> str | None:
    stack: list[str] = []
    in_string = False
    escaped = False
    pairs = {"{": "}", "[": "]"}
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in pairs:
            stack.append(pairs[char])
        elif char in "}]":
            if not stack or stack.pop() != char:
                return None
            if not stack:
                return text[start : index + 1]
    return None


def _loads(candidate: str) -> Any:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return json.loads(_TRAILING_COMMA.sub(r"\1", candidate))


def extract_json(text: str | None) -> Any:
    """Parse the first JSON object (or array) found in ``text``.

    Handles code fences, reasoning blocks, prose around the JSON and trailing commas.
    Raises ``ValueError`` when nothing parseable is found.
    """
    cleaned = strip_thinking(text or "").strip()
    if not cleaned:
        raise ValueError("empty response")
    candidates = [cleaned]
    candidates += [match.group(1) for match in _FENCE.finditer(cleaned)]
    for opener in ("{", "["):
        position = cleaned.find(opener)
        if position >= 0:
            block = _balanced_block(cleaned, position)
            if block:
                candidates.append(block)
    for candidate in candidates:
        try:
            return _loads(candidate.strip())
        except (json.JSONDecodeError, ValueError):
            continue
    raise ValueError("no valid JSON found in the model response")
