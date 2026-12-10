"""Code Search: finds the files the Coder needs for a task.

Cheap first: task files, files named in feedback and keyword matches. The LLM is consulted
only when there are more candidates than fit in the Coder's context.
"""

from __future__ import annotations

import re

from ..state import RelevantFile, Task
from .base import AgentContext, AgentResult, BaseAgent, register_agent

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "should", "must", "will", "are", "was",
    "use", "using", "add", "create", "make", "build", "implement", "file", "files", "module", "code",
    "function", "functions", "each", "all", "any", "when", "then", "than", "also", "can", "has", "have",
    "not", "but", "per", "via", "its", "their", "them", "user", "users", "new", "data", "task",
}
PATH_PATTERN = re.compile(r"[\w./\\-]+\.(?:py|txt|toml|md|cfg|ini|json|ya?ml|html|css|js)\b")


def keywords(text: str, limit: int = 30) -> list[str]:
    words: list[str] = []
    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text):
        lowered = token.lower()
        for part in [lowered, *lowered.split("_")]:
            if len(part) >= 3 and part not in STOPWORDS and part not in words:
                words.append(part)
    return words[:limit]


def paths_in(text: str, ctx: AgentContext) -> list[str]:
    """Workspace files mentioned in free text such as test output or review findings."""
    root = ctx.workspace.root.as_posix().lower()
    found: list[str] = []
    for match in PATH_PATTERN.findall(text or ""):
        path = match.replace("\\", "/")
        if path.lower().startswith(root + "/"):
            path = path[len(root) + 1 :]
        path = ctx.workspace.normalize(path)
        if ctx.workspace.exists(path) and path not in found:
            found.append(path)
    # Files people name without an extension ("add a changelog to the README").
    for name in ("README.md", "requirements.txt", "app.py"):
        stem = name.split(".")[0].lower()
        if name not in found and ctx.workspace.exists(name) and re.search(rf"\b{stem}\b", (text or "").lower()):
            found.append(name)
    return found


@register_agent
class CodeSearchAgent(BaseAgent):
    name = "code_search"
    title = "Search"
    description = "Finds the existing files the Coder must read for each task."
    icon = "search"
    color = "teal"

    async def run(self, ctx: AgentContext, task: Task | None = None) -> AgentResult:
        if task is None:
            return AgentResult(status="skipped", summary="No task")
        limit = ctx.settings.context.max_relevant_files
        ctx.set_agent(self.name, "running", f"Searching context for {task.id}")
        files = ctx.workspace.list_files()
        if not files:
            ctx.state.relevant_files[task.id] = []
            ctx.save("relevant_files")
            ctx.log(self.name, f"{task.id}: workspace is empty, starting from scratch")
            ctx.set_agent(self.name, "done", "Empty workspace")
            return AgentResult(summary="Empty workspace")

        chosen: dict[str, str] = {}
        for path in task.files:
            if ctx.workspace.exists(path):
                chosen[ctx.workspace.normalize(path)] = "listed in the task"
        for path in paths_in(task.description + "\n" + "\n".join(ctx.state.feedback if task.kind == "fix" else []), ctx):
            chosen.setdefault(path, "mentioned in the feedback")
        if "requirements.txt" in files:
            chosen.setdefault("requirements.txt", "project dependencies")

        terms = keywords(" ".join([task.title, task.description, *task.acceptance, *task.files]))
        ranked = [path for path, _score in ctx.workspace.search(terms, limit=25) if path not in chosen]
        remaining = max(0, limit - len(chosen))
        if len(ranked) <= remaining:
            for path in ranked:
                chosen[path] = "keyword match"
        elif remaining > 0:
            for item in await self._select(ctx, task, ranked, remaining):
                chosen.setdefault(item.path, item.reason)

        relevant = [RelevantFile(path=p, reason=r) for p, r in list(chosen.items())[: max(limit, len(task.files))]]
        ctx.state.relevant_files[task.id] = relevant
        ctx.save("relevant_files")
        names = ", ".join(r.path for r in relevant[:6]) + (" …" if len(relevant) > 6 else "")
        ctx.log(self.name, f"{task.id}: {len(relevant)} relevant file(s): {names}" if relevant else f"{task.id}: no related files")
        ctx.set_agent(self.name, "done", f"{len(relevant)} files for {task.id}")
        return AgentResult(summary=f"{len(relevant)} files", data={"files": [r.path for r in relevant]})

    async def _select(self, ctx: AgentContext, task: Task, candidates: list[str], limit: int) -> list[RelevantFile]:
        listing = []
        for path in candidates:
            outline = ctx.workspace.outline(path) if path.endswith(".py") else []
            listing.append(path + ("\n    " + "\n    ".join(outline[:12]) if outline else ""))
        user = (
            f"TASK {task.id}: {task.title}\n{task.description}\n\nCANDIDATE FILES:\n" + "\n".join(listing)
        )
        try:
            data = await ctx.chat_json(self.name, "code_search.select", ctx.prompt("code_search", max_files=limit), user)
        except Exception as exc:
            ctx.log(self.name, f"Selection fell back to keyword ranking ({exc})", level="warn")
            return [RelevantFile(path=p, reason="keyword match") for p in candidates[:limit]]
        picked: list[RelevantFile] = []
        for item in (data.get("files") if isinstance(data, dict) else data) or []:
            path = item.get("path") if isinstance(item, dict) else item
            if isinstance(path, str) and ctx.workspace.normalize(path) in candidates:
                reason = item.get("reason", "") if isinstance(item, dict) else ""
                picked.append(RelevantFile(path=ctx.workspace.normalize(path), reason=str(reason)))
        return picked[:limit] or [RelevantFile(path=p, reason="keyword match") for p in candidates[:limit]]
