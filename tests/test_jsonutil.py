import pytest

from agentcoder.jsonutil import extract_json, strip_thinking


def test_plain_object():
    assert extract_json('{"a": 1}') == {"a": 1}


def test_fenced_with_prose_around():
    text = 'Here is the plan:\n```json\n{"tasks": [{"id": "T1"}]}\n```\nThanks!'
    assert extract_json(text) == {"tasks": [{"id": "T1"}]}


def test_embedded_object_with_braces_in_strings():
    text = 'Sure. {"msg": "use {curly} braces", "n": [1, 2]} trailing words'
    assert extract_json(text) == {"msg": "use {curly} braces", "n": [1, 2]}


def test_trailing_commas_are_tolerated():
    assert extract_json('{"a": [1, 2,], "b": 3,}') == {"a": [1, 2], "b": 3}


def test_reasoning_blocks_are_removed():
    assert extract_json("<think>maybe {not this}</think>\n{\"ok\": true}") == {"ok": True}
    assert strip_thinking("thinking out loud</think>answer") == "answer"


def test_array():
    assert extract_json("result: [1, 2, 3]") == [1, 2, 3]


@pytest.mark.parametrize("text", ["", "no json here", "{broken"])
def test_errors(text):
    with pytest.raises(ValueError):
        extract_json(text)
