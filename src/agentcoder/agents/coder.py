"""Coder: writes complete files for a task, and fixes issues reported by the gates."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..state import Task
from ..workspace import WorkspaceError
from .base import AgentContext, AgentResult, BaseAgent, register_agent
from .supervisor import fix_package_dir

FILE_BLOCK = re.compile(r"<file\s+path\s*=\s*[\"']([^\"']+)[\"']\s*>[ \t]*\r?\n?(.*?)</file\s*>", re.S | re.I)
DELETE_BLOCK = re.compile(r"<delete\s+path\s*=\s*[\"']([^\"']+)[\"']\s*/?>", re.I)
MARKDOWN_FILE = re.compile(
    r"(?:^|\n)(?:#{1,6}\s*|\*\*|File:\s*|`)?`?([\w./-]+\.[A-Za-z0-9]+)`?(?:\*\*)?:?\s*\n```[\w+-]*\n(.*?)\n```", re.S
)


@dataclass
class FileOp:
    path: str
    content: str | None  # None = delete


def _strip_fences(content: str) -> str:
    lines = content.strip("\n").splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
    return "\n".join(lines) + "\n" if lines else ""


def parse_file_blocks(text: str) -> tuple[list[FileOp], str]:
    """Extract file operations and the short note that precedes them."""
    ops: list[FileOp] = []
    for match in FILE_BLOCK.finditer(text):
        ops.append(FileOp(match.group(1).strip(), _strip_fences(match.group(2))))
    for match in DELETE_BLOCK.finditer(text):
        ops.append(FileOp(match.group(1).strip(), None))
    if not ops:  # fallback: "### path/to/file.py" followed by a fenced block
        for match in MARKDOWN_FILE.finditer(text):
            ops.append(FileOp(match.group(1).strip(), match.group(2) + "\n"))
    first = min((m.start() for m in (FILE_BLOCK.search(text), DELETE_BLOCK.search(text)) if m), default=len(text))
    note = re.sub(r"\s+", " ", text[:first]).strip()[:400]
    return ops, note


@register_agent
class CoderAgent(BaseAgent):
    name = "coder"
    title = "Coder"
    description = "Writes complete, working code for each task and fixes what the gates report."
    icon = "code"
    color = "blue"

    async def run(self, ctx: AgentContext, task: Task | None = None) -> AgentResult:
        if task is None:
            return AgentResult(status="skipped", summary="No task")
        fixing = task.kind == "fix"
        ctx.set_agent(self.name, "running", f"{'Fixing' if fixing else 'Implementing'} {task.id}: {task.title}")
        ctx.log(self.name, f"{'Fixing issues' if fixing else 'Working on'} {task.id}: {task.title}")
        system = ctx.prompt("coder")
        user = self.build_prompt(ctx, task)
        purpose = "coder.fix" if fixing else "coder.implement"
        text = await ctx.chat(self.name, purpose, system, user)
        ops, note = parse_file_blocks(text)
        if not ops:
            ctx.log(self.name, "No files found in the reply; asking again with the exact format", level="warn")
            reminder = (
                "\n\nREMINDER: output every file as <file path=\"relative/path\">full content</file>. "
                "Your previous reply contained no <file> blocks."
            )
            text = await ctx.chat(self.name, purpose, system, user + reminder)
            ops, note = parse_file_blocks(text)
        if not ops:
            ctx.set_agent(self.name, "error", f"No files produced for {task.id}")
            return AgentResult(status="failed", summary="The model did not produce any files")

        written = 0
        package = ctx.state.plan.package_name if ctx.state.plan else ""
        for op in ops:
            if package:
                op.path = fix_package_dir(ctx.workspace.normalize(op.path), package)
            try:
                if op.content is None:
                    changed = ctx.delete_file(op.path, agent=self.name, task_id=task.id)
                else:
                    changed = ctx.write_file(op.path, op.content, agent=self.name, task_id=task.id)
            except WorkspaceError as exc:
                ctx.log(self.name, f"Skipped unsafe path: {exc}", level="warn")
                continue
            written += 1 if changed else 0
        if note:
            ctx.log(self.name, note)
        ctx.set_agent(self.name, "done", f"{task.id}: {written} file(s) changed")
        return AgentResult(summary=f"{written} file(s) changed", data={"note": note})

    def build_prompt(self, ctx: AgentContext, task: Task) -> str:
        state, settings = ctx.state, ctx.settings.context
        plan = state.plan
        req = state.requirements
        lines = [
            f"PROJECT: {req.project_name if req and req.project_name else state.display_name}",
            f"PACKAGE: {plan.package_name if plan else 'app'}",
            f"UI: {state.options.ui}",
        ]
        if plan:
            lines += [f"ARCHITECTURE: {plan.architecture}", "PLAN:"]
            for t in plan.tasks:
                if t.kind == "build":
                    lines.append(f"- {t.id} [{t.status}] {t.title}: {', '.join(t.files)}")
        if req:
            lines += ["REQUIREMENTS:", *[f"- {r}" for r in req.functional]]
            if req.assumptions:
                lines += ["ASSUMPTIONS:", *[f"- {a}" for a in req.assumptions]]
        if state.clarifications:
            lines += ["DECISIONS FROM THE USER:", *[f"- {c.question} -> {c.answer}" for c in state.clarifications]]
        if state.options.notes:
            lines.append(f"NOTES FROM THE USER: {state.options.notes}")

        lines += ["", "REPOSITORY MAP:", ctx.workspace.repo_map(settings.repo_map_chars), ""]
        budget = settings.max_context_chars
        relevant = state.relevant_files.get(task.id, [])
        if relevant:
            lines.append("CURRENT CONTENT OF RELEVANT FILES:")
        for item in relevant:
            content = ctx.workspace.read(item.path, max_chars=settings.max_file_chars)
            if content is None or len(content) > budget:
                continue
            budget -= len(content)
            lines.append(f'<current_file path="{item.path}">\n{content}</current_file>')

        lines += [
            "",
            f"TASK_ID: {task.id}",
            f"TITLE: {task.title}",
            f"DESCRIPTION: {task.description}",
            f"FILES TO CREATE OR MODIFY: {', '.join(task.files) or '(decide)'}",
        ]
        if task.acceptance:
            lines += ["ACCEPTANCE CRITERIA:", *[f"- {a}" for a in task.acceptance]]
        if task.kind == "fix" and state.feedback:
            lines += ["", "FEEDBACK TO ADDRESS (from tests, review or the human):", *state.feedback]
        lines += ["", "Write the complete content of every file needed for this task now."]
        return "\n".join(lines)
