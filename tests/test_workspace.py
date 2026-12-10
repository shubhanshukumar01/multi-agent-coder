import shutil

import pytest

from agentcoder.workspace import Workspace, WorkspaceError

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


@pytest.fixture
def ws(tmp_path):
    workspace = Workspace(tmp_path / "ws")
    workspace.init()
    return workspace


@pytest.mark.parametrize("bad", ["../escape.py", "/etc/passwd", "C:/Windows/x.py", ".git/config", "a/../../b.py", ""])
def test_unsafe_paths_are_rejected(ws, bad):
    with pytest.raises(WorkspaceError):
        ws.safe_path(bad)


def test_write_read_delete_and_diff(ws):
    change = ws.write("pkg/core.py", "x = 1\n")
    assert change["action"] == "created" and change["additions"] == 1
    assert ws.read("pkg/core.py") == "x = 1\n"
    assert ws.write("pkg/core.py", "x = 1\n") is None  # unchanged content is not a change
    change = ws.write("pkg/core.py", "x = 2\n")
    assert change["action"] == "modified"
    assert "-x = 1" in change["diff"] and "+x = 2" in change["diff"]
    assert "pkg/core.py" in ws.list_files()
    assert ws.delete("pkg/core.py")["action"] == "deleted"
    assert not ws.exists("pkg/core.py")


def test_repo_map_and_search(ws):
    ws.write("sales/core.py", "def summarize_sales(rows):\n    '''Totals.'''\n    return rows\n\nclass Report:\n    pass\n")
    ws.write("notes.md", "nothing relevant")
    assert "summarize_sales(rows)" in ws.repo_map()
    assert ws.search(["sales", "summarize"])[0][0] == "sales/core.py"


@needs_git
def test_git_branches_commit_and_merge(ws, tmp_path):
    ws.write("app.py", "print('v1')\n")
    assert ws.commit("T1: first") is not None
    assert ws.commit("nothing changed") is None
    stats = ws.diff_stats()
    assert stats["files"] == 1 and stats["list"][0]["path"] == "app.py"
    assert ws.merge_to_main("Merge agents/work")
    subjects = [entry["subject"] for entry in ws.log()]
    assert subjects[0] == "Merge agents/work" and "T1: first" in subjects
    exported = ws.export(tmp_path / "exported")
    assert (exported / "app.py").read_text() == "print('v1')\n"


@needs_git
def test_seed_existing_project(tmp_path):
    seed = tmp_path / "seed"
    (seed / ".venv").mkdir(parents=True)
    (seed / ".venv" / "junk.txt").write_text("x")
    (seed / "main.py").write_text("print('hello')\n")
    ws = Workspace(tmp_path / "ws")
    ws.init(str(seed))
    assert ws.list_files() == ["main.py"]
    assert ws.log()[-1]["subject"] == "Seed existing project"
