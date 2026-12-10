"""The whole agent team, end to end, with the offline Demo provider and an automatic human."""

import asyncio
from pathlib import Path

import pytest
from helpers import CLEAR_BRD, REPO_ROOT, SALES_BRD, approve_all, make_config

from agentcoder.agents import AGENT_REGISTRY, BaseAgent, load_custom_agents
from agentcoder.runs import RunManager
from agentcoder.state import RunOptions

TIMEOUT = 240


async def run_to_end(config, brd, responder, ui="none"):
    manager = RunManager(config)
    run = await manager.create(brd_filename="sales.md", brd_bytes=brd.encode(), options=RunOptions(ui=ui), responder=responder)
    await asyncio.wait_for(run.task, TIMEOUT)
    return run


async def test_question_fix_round_review_and_merge(tmp_path):
    kinds = []

    def responder(request):
        kinds.append(request.kind)
        return approve_all(request)

    run = await run_to_end(make_config(tmp_path), SALES_BRD, responder)
    state = run.state
    assert state.status == "completed", state.error
    # The BRD left the export format open ("TBD"), so the Supervisor asked; then the merge was approved.
    assert kinds == ["questions", "merge_approval"]
    assert state.clarifications and state.clarifications[0].answer
    # The Coder's first version has a bug: the Tester catches it and a fix round repairs it.
    assert [report.success for report in state.test_reports] == [False, True]
    assert state.iteration == 1 and state.plan.tasks[-1].id == "FIX1"
    assert all(task.status == "done" for task in state.plan.tasks)
    assert state.reviews and not state.reviews[-1].blocking
    assert state.summary and state.usage
    # Delivered: merged into main and exported.
    assert state.merged and state.approval["decision"] == "approve"
    output = Path(state.output_path)
    assert (output / "README.md").exists() and (output / "requirements.txt").exists()
    subjects = [entry["subject"] for entry in run.workspace.log()]
    assert subjects[0].startswith("Merge agents/work")
    assert any(s.startswith("T1:") for s in subjects) and any(s.startswith("FIX1:") for s in subjects)
    # Every step was streamed as events and persisted for replay.
    types = {event["type"] for event in run.bus.history}
    assert {"agent.log", "file.changed", "llm.end", "human.request", "run.status"} <= types
    assert (run.dir / "events.jsonl").exists() and (run.dir / "state.json").exists()


async def test_no_questions_when_brd_is_clear(tmp_path):
    kinds = []
    run = await run_to_end(make_config(tmp_path), CLEAR_BRD, lambda r: kinds.append(r.kind) or approve_all(r))
    assert run.state.status == "completed"
    assert kinds == ["merge_approval"]


async def test_hitl_never_and_requested_changes(tmp_path):
    answers = iter([{"decision": "changes", "comment": "Please add a changelog to the README"}, {"decision": "approve"}])
    kinds = []

    def responder(request):
        kinds.append(request.kind)
        return next(answers)

    config = make_config(tmp_path, hitl={"mode": "never"})
    run = await run_to_end(config, SALES_BRD, responder, ui="streamlit")
    state = run.state
    assert state.status == "completed", state.error
    assert kinds == ["merge_approval", "merge_approval"]  # no questions, two reviews by the human
    assert state.requirements.assumptions  # the open point became a recorded assumption
    assert "Changelog" in run.workspace.read("README.md")
    assert "README.md" in [f.path for f in state.relevant_files["FIX2"]]  # "the README" in the feedback is found
    assert run.workspace.exists("app.py")  # the requested Streamlit interface
    assert state.iteration == 2


async def test_rejection_does_not_merge(tmp_path):
    run = await run_to_end(make_config(tmp_path), CLEAR_BRD, lambda r: {"decision": "reject", "comment": "Not needed"})
    assert run.state.status == "rejected"
    assert not run.state.merged and run.state.output_path in (None, "")


async def test_without_merge_approval(tmp_path):
    def responder(request):
        raise AssertionError(f"nobody should be asked, got {request.kind}")

    config = make_config(tmp_path, workflow={"require_merge_approval": False})
    run = await run_to_end(config, CLEAR_BRD, responder)
    assert run.state.status == "completed" and run.state.merged


async def test_custom_gate_plugin(tmp_path):
    plugin = REPO_ROOT / "examples" / "plugins" / "docstring_gate.py"
    config = make_config(
        tmp_path,
        custom_agents={"docstring_gate": f"{plugin}:DocstringGate"},
        workflow={"gates": ["tester", "reviewer", "docstring_gate"]},
    )
    run = await run_to_end(config, CLEAR_BRD, approve_all)
    assert run.state.status == "completed", run.state.error
    assert run.state.agents["docstring_gate"].status == "done"
    assert any(e["agent"] == "docstring_gate" for e in run.bus.history if e["type"] == "agent.log")


def test_custom_agent_name_must_match_key(tmp_path):
    plugin = REPO_ROOT / "examples" / "plugins" / "docstring_gate.py"
    with pytest.raises(ValueError, match="must match"):
        load_custom_agents({"docs": f"{plugin}:DocstringGate"})
    assert "docs" not in AGENT_REGISTRY
    assert issubclass(AGENT_REGISTRY.get("tester"), BaseAgent)


async def test_preflight_reports_missing_key(tmp_path):
    config = make_config(tmp_path, default_model={"provider": "openai", "model": "gpt-5"})
    with pytest.raises(ValueError, match="API key"):
        await RunManager(config).create(brd_filename="b.md", brd_bytes=CLEAR_BRD.encode(), options=RunOptions())


def test_plan_parser_repairs_small_model_mistakes(tmp_path):
    from agentcoder.agents.supervisor import SupervisorAgent

    class Ctx:  # just enough context for _parse_plan
        state = type("S", (), {"requirements": None, "display_name": "Sales summary"})()
        settings = make_config(tmp_path).settings
        workspace = __import__("agentcoder.workspace", fromlist=["Workspace"]).Workspace(tmp_path / "ws")

    plan = SupervisorAgent()._parse_plan({
        "package_name": "sales_summary",
        "tasks": [
            {"id": "T1", "title": "Core", "files": ["pkg/core.py", "pkg/__init__.py"]},
            {"id": "-2", "title": "More", "files": ["pkg/core.py"]},
            {"id": "T1", "title": "Duplicate id", "files": ["tests/test_core.py"]},
        ],
    }, Ctx())
    assert [t.id for t in plan.tasks] == ["T1", "T2", "T3"]
    assert plan.tasks[0].files == ["sales_summary/core.py", "sales_summary/__init__.py"]
