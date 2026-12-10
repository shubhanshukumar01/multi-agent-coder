from agentcoder.agents.coder import parse_file_blocks


def test_file_and_delete_blocks():
    text = (
        "Implemented the loader.\n"
        '<file path="pkg/core.py">\ndef add(a, b):\n    return a + b\n</file>\n'
        '<file path="README.md">\n```markdown\n# Title\n```\n</file>\n'
        '<delete path="old.py"/>\n'
    )
    ops, note = parse_file_blocks(text)
    by_path = {op.path: op.content for op in ops}
    assert by_path["pkg/core.py"] == "def add(a, b):\n    return a + b\n"
    assert by_path["README.md"] == "# Title\n"  # fences inside a block are stripped
    assert by_path["old.py"] is None
    assert note == "Implemented the loader."


def test_markdown_fallback():
    text = "### pkg/cli.py\n```python\nprint('hi')\n```\n"
    ops, _ = parse_file_blocks(text)
    assert [(op.path, op.content) for op in ops] == [("pkg/cli.py", "print('hi')\n")]


def test_nothing_to_parse():
    ops, note = parse_file_blocks("I could not do it.")
    assert ops == []
    assert note == "I could not do it."


def test_placeholder_package_dirs_are_rewritten():
    from agentcoder.agents.supervisor import fix_package_dir

    assert fix_package_dir("pkg/core.py", "sales_summary") == "sales_summary/core.py"
    assert fix_package_dir("<package_name>/cli.py", "sales_summary") == "sales_summary/cli.py"
    assert fix_package_dir("tests/test_core.py", "sales_summary") == "tests/test_core.py"
    assert fix_package_dir("README.md", "sales_summary") == "README.md"
