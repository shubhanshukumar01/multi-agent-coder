"""Shared state: the single source of truth every agent reads and writes.

It holds the task (BRD), the plan, files changed, test results, review findings and the human
decisions. It is persisted to ``state.json`` after every change and streamed to the UI as patches.
"""

from __future__ import annotations

import time
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from .config import ModelChoice

RunStatus = Literal[
    "queued", "running", "waiting_human", "completed", "failed", "cancelled", "rejected", "interrupted"
]
ACTIVE_STATUSES = {"queued", "running", "waiting_human"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "rejected", "interrupted"}
UIKind = Literal["none", "streamlit", "gradio", "fastapi"]


def now() -> float:
    return time.time()


class AgentState(BaseModel):
    status: Literal["idle", "running", "waiting", "done", "error", "skipped"] = "idle"
    message: str = ""
    updated_at: float = Field(default_factory=now)


class Question(BaseModel):
    id: str
    question: str
    why: str = ""
    options: list[str] = Field(default_factory=list)


class Clarification(BaseModel):
    question: str
    answer: str


class Requirements(BaseModel):
    project_name: str = ""
    summary: str = ""
    functional: list[str] = Field(default_factory=list)
    non_functional: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)


class Task(BaseModel):
    id: str
    title: str
    description: str = ""
    files: list[str] = Field(default_factory=list)
    acceptance: list[str] = Field(default_factory=list)
    kind: Literal["build", "fix"] = "build"
    status: Literal["pending", "in_progress", "done", "failed"] = "pending"
    notes: str = ""


class Plan(BaseModel):
    package_name: str
    architecture: str = ""
    tasks: list[Task] = Field(default_factory=list)
    test_strategy: str = ""
    run_instructions: str = ""


class RelevantFile(BaseModel):
    path: str
    reason: str = ""


class FileChange(BaseModel):
    path: str
    action: Literal["created", "modified", "deleted"]
    agent: str
    task_id: str = ""
    iteration: int = 0
    additions: int = 0
    deletions: int = 0
    diff: str = ""
    ts: float = Field(default_factory=now)


class TestFailure(BaseModel):
    __test__: ClassVar[bool] = False
    test: str
    kind: str = "failure"
    message: str = ""
    details: str = ""


class TestReport(BaseModel):
    __test__: ClassVar[bool] = False
    iteration: int = 0
    ran: bool = False
    success: bool = False
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    duration: float = 0.0
    command: str = ""
    output: str = ""
    note: str = ""
    failures: list[TestFailure] = Field(default_factory=list)
    ts: float = Field(default_factory=now)


class ReviewFinding(BaseModel):
    severity: Literal["blocker", "major", "minor", "info"] = "minor"
    category: str = "bug"
    file: str = ""
    line: int = 0
    message: str
    suggestion: str = ""
    source: Literal["llm", "static", "ruff"] = "llm"


class ReviewReport(BaseModel):
    iteration: int = 0
    verdict: Literal["approve", "changes_requested"] = "approve"
    summary: str = ""
    findings: list[ReviewFinding] = Field(default_factory=list)
    blocking: bool = False
    ts: float = Field(default_factory=now)


class HumanRequest(BaseModel):
    id: str
    kind: Literal["questions", "confirm_requirements", "plan_approval", "merge_approval", "input"]
    agent: str
    title: str
    message: str = ""
    questions: list[Question] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending", "answered", "cancelled", "expired"] = "pending"
    response: dict[str, Any] | None = None
    created_at: float = Field(default_factory=now)
    answered_at: float | None = None


class Usage(BaseModel):
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


class RunOptions(BaseModel):
    project_name: str = ""
    ui: UIKind = "streamlit"
    notes: str = ""
    model: ModelChoice | None = None
    seed_path: str | None = None


class SharedState(BaseModel):
    run_id: str
    created_at: float = Field(default_factory=now)
    updated_at: float = Field(default_factory=now)
    finished_at: float | None = None
    status: RunStatus = "queued"
    phase: str = "queued"
    current_agent: str | None = None

    # The task
    brd_filename: str = ""
    brd_text: str = ""
    options: RunOptions = Field(default_factory=RunOptions)
    model_label: str = ""

    # Understanding & plan
    requirements: Requirements | None = None
    clarifications: list[Clarification] = Field(default_factory=list)
    plan: Plan | None = None

    # Work
    relevant_files: dict[str, list[RelevantFile]] = Field(default_factory=dict)
    files_changed: list[FileChange] = Field(default_factory=list)
    test_reports: list[TestReport] = Field(default_factory=list)
    reviews: list[ReviewReport] = Field(default_factory=list)
    iteration: int = 0
    feedback: list[str] = Field(default_factory=list)
    open_issues: list[str] = Field(default_factory=list)

    # People & agents
    human_requests: list[HumanRequest] = Field(default_factory=list)
    approval: dict[str, Any] = Field(default_factory=dict)
    agents: dict[str, AgentState] = Field(default_factory=dict)
    usage: dict[str, Usage] = Field(default_factory=dict)

    # Delivery
    merged: bool = False
    output_path: str = ""
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)
    error: str = ""

    @property
    def display_name(self) -> str:
        if self.options.project_name:
            return self.options.project_name
        if self.requirements and self.requirements.project_name:
            return self.requirements.project_name
        if self.brd_filename:
            return self.brd_filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").strip() or "Untitled"
        return "Untitled project"

    @property
    def pending_requests(self) -> list[HumanRequest]:
        return [r for r in self.human_requests if r.status == "pending"]
