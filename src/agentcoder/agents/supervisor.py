"""Supervisor: understands the BRD, asks only essential questions, plans, and summarizes."""

from __future__ import annotations

import json
import re
from typing import Any

from ..state import Clarification, Plan, Question, Requirements, Task
from .base import AgentContext, AgentError, AgentResult, BaseAgent, register_agent

UI_GUIDELINES = {
    "none": "Interface: command line only. Do not build a graphical interface.",
    "streamlit": (
        "Interface: a Streamlit app in app.py at the project root, run with `streamlit run app.py`. "
        "Make it clean and minimal: st.set_page_config(page_title=..., layout='wide'), a short title and caption, "
        "inputs in the sidebar or a form, one primary action button, results with st.dataframe / st.metric, "
        "st.download_button for outputs, and friendly st.error messages. Never put business logic in app.py: "
        "import it from the package. Add streamlit to requirements.txt. Do not write tests that import app.py."
    ),
    "gradio": (
        "Interface: a Gradio app in app.py at the project root, run with `python app.py`, built with gr.Blocks: "
        "a title, clearly labeled inputs, one primary button and tidy outputs (gr.Dataframe, gr.File for downloads). "
        "Business logic stays in the package. Add gradio to requirements.txt. Do not write tests that import app.py."
    ),
    "fastapi": (
        "Interface: a FastAPI app in <package_name>/api.py, run with `uvicorn <package_name>.api:app`, plus a "
        "single-page UI at <package_name>/static/index.html served at '/'. Use clean, minimal HTML and CSS "
        "(system font, generous spacing, one accent color) and fetch() calls to the JSON endpoints. "
        "Add fastapi, uvicorn and httpx to requirements.txt and test the API with fastapi.testclient."
    ),
}


def str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    items: list[str] = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            item = item.get("description") or item.get("text") or item.get("requirement") or json.dumps(item)
        text = str(item).strip()
        if text:
            items.append(text)
    return items


def package_name(value: str, fallback: str) -> str:
    name = re.sub(r"[^a-z0-9_]+", "_", (value or fallback or "tool").lower()).strip("_") or "tool"
    if name[0].isdigit():
        name = "tool_" + name
    return name[:40].rstrip("_")


#: Folder names small models copy from examples instead of using the real package name.
PLACEHOLDER_DIRS = {
    "pkg", "package", "package_name", "<package_name>", "snake_case_package_name", "your_package",
    "your_package_name", "my_package", "mypackage", "<pkg>", "{package_name}",
}


def fix_package_dir(path: str, pkg: str) -> str:
    """Rewrite ``pkg/core.py``-style placeholder paths to the plan's real package folder."""
    head, sep, rest = path.partition("/")
    if sep and head.lower() in PLACEHOLDER_DIRS:
        return f"{pkg}/{rest}"
    return path


@register_agent
class SupervisorAgent(BaseAgent):
    name = "supervisor"
    title = "Supervisor"
    description = "Reads the BRD, asks only essential questions, plans the work and routes it between agents."
    icon = "sparkles"
    color = "indigo"

    async def run(self, ctx: AgentContext, task: Any = None) -> AgentResult:
        await self.analyze(ctx)
        await self.clarify(ctx)
        await self.plan(ctx)
        return AgentResult(summary="Plan ready")

    # ------------------------------------------------------------------ analyze
    async def analyze(self, ctx: AgentContext) -> Requirements:
        state, options = ctx.state, ctx.state.options
        ctx.set_agent(self.name, "running", "Reading the requirements document")
        ctx.log(self.name, f"Reading {state.brd_filename or 'the BRD'} ({len(state.brd_text):,} characters)")
        system = ctx.prompt("supervisor_analyze", max_questions=ctx.settings.hitl.max_questions)
        parts = [
            f"PROJECT_NAME_HINT: {options.project_name or '(none)'}",
            f"UI: {options.ui}",
            f"NOTES FROM THE USER: {options.notes or '(none)'}",
        ]
        existing = ctx.workspace.list_files()
        if existing:
            parts.append("EXISTING PROJECT (extend it, don't start over):\n" + ctx.workspace.repo_map(4000))
        parts += ["", "<brd>", state.brd_text[: ctx.settings.context.max_brd_chars], "</brd>"]
        data = await ctx.chat_json(self.name, "supervisor.analyze", system, "\n".join(parts))
        if not isinstance(data, dict):
            raise AgentError("The Supervisor's analysis was not a JSON object")

        questions: list[Question] = []
        for index, raw in enumerate(data.get("questions") or []):
            if isinstance(raw, str):
                raw = {"question": raw}
            if not isinstance(raw, dict) or not str(raw.get("question") or "").strip():
                continue
            qid = str(raw.get("id") or f"q{index + 1}")
            if any(q.id == qid for q in questions):
                qid = f"q{index + 1}"
            questions.append(Question(
                id=qid,
                question=str(raw["question"]).strip(),
                why=str(raw.get("why") or "").strip(),
                options=str_list(raw.get("options"))[:4],
            ))
        requirements = Requirements(
            project_name=options.project_name or str(data.get("project_name") or "").strip()[:80],
            summary=str(data.get("summary") or "").strip(),
            functional=str_list(data.get("functional_requirements") or data.get("functional")),
            non_functional=str_list(data.get("non_functional_requirements") or data.get("non_functional")),
            inputs=str_list(data.get("inputs")),
            outputs=str_list(data.get("outputs")),
            assumptions=str_list(data.get("assumptions")),
            questions=questions[: ctx.settings.hitl.max_questions],
        )
        if not requirements.project_name:
            requirements.project_name = state.display_name
        state.requirements = requirements
        ctx.save("requirements")
        detail = f"{len(requirements.functional)} requirements, {len(requirements.assumptions)} assumptions"
        if requirements.questions:
            detail += f", {len(requirements.questions)} open question(s)"
        ctx.log(self.name, f"Understood the BRD: {detail}")
        ctx.set_agent(self.name, "done", "Requirements extracted")
        return requirements

    # ------------------------------------------------------------------ clarify (human in the loop)
    async def clarify(self, ctx: AgentContext) -> None:
        state = ctx.state
        requirements = state.requirements or Requirements()
        mode = ctx.settings.hitl.mode
        questions = requirements.questions
        if mode == "never" or (mode == "auto" and not questions):
            if questions:
                for q in questions:
                    state.clarifications.append(Clarification(question=q.question, answer="Not asked: the agents decided."))
                ctx.save("clarifications")
                ctx.log(self.name, "Questions are turned off, so the agents will decide and record assumptions")
            else:
                ctx.log(self.name, "No blocking questions; continuing with documented assumptions")
            return

        ctx.set_phase("clarifying")
        if questions:
            ctx.set_agent(self.name, "waiting", f"Waiting for your answer to {len(questions)} question(s)")
            ctx.log(self.name, "I need a decision the BRD doesn't cover", level="attention")
            response = await ctx.human.ask(
                kind="questions",
                agent=self.name,
                title="A few questions before we start" if len(questions) > 1 else "One question before we start",
                message="The BRD leaves something open that changes what gets built. Answer what you can; "
                "anything left blank is decided by the agents.",
                questions=questions,
                details={"summary": requirements.summary, "assumptions": requirements.assumptions},
                timeout=ctx.settings.hitl.question_timeout_seconds,
            )
            answers = response.get("answers") or {}
            for q in questions:
                answer = str(answers.get(q.id) or "").strip()
                state.clarifications.append(
                    Clarification(question=q.question, answer=answer or "No preference: use your best judgment.")
                )
        else:
            ctx.set_agent(self.name, "waiting", "Waiting for you to confirm the requirements")
            response = await ctx.human.ask(
                kind="confirm_requirements",
                agent=self.name,
                title="Confirm the requirements",
                message="Here is how the team understood your BRD. Add anything that's missing, then continue.",
                details={
                    "summary": requirements.summary,
                    "functional": requirements.functional,
                    "assumptions": requirements.assumptions,
                },
                timeout=ctx.settings.hitl.question_timeout_seconds,
            )
        comment = str(response.get("comment") or "").strip()
        if comment:
            state.clarifications.append(Clarification(question="Additional guidance from you", answer=comment))
        ctx.save("clarifications")
        ctx.log("human", "Answered the Supervisor's questions" if questions else "Confirmed the requirements")
        ctx.set_agent(self.name, "done", "Clarifications received")

    # ------------------------------------------------------------------ plan
    def _plan_context(self, ctx: AgentContext) -> str:
        state = ctx.state
        req = state.requirements or Requirements()
        lines = [
            f"PROJECT: {req.project_name or state.display_name}",
            f"UI: {state.options.ui}",
            f"SUMMARY: {req.summary}",
            "FUNCTIONAL REQUIREMENTS:", *[f"- {r}" for r in req.functional],
            "NON-FUNCTIONAL REQUIREMENTS:", *[f"- {r}" for r in req.non_functional],
            "INPUTS:", *[f"- {r}" for r in req.inputs],
            "OUTPUTS:", *[f"- {r}" for r in req.outputs],
            "ASSUMPTIONS:", *[f"- {r}" for r in req.assumptions],
        ]
        if state.clarifications:
            lines.append("DECISIONS FROM THE USER:")
            lines += [f"- Q: {c.question}\n  A: {c.answer}" for c in state.clarifications]
        if state.options.notes:
            lines.append(f"NOTES FROM THE USER: {state.options.notes}")
        if ctx.workspace.list_files():
            lines.append("EXISTING FILES:\n" + ctx.workspace.repo_map(ctx.settings.context.repo_map_chars))
        return "\n".join(lines)

    async def plan(self, ctx: AgentContext, feedback: str = "") -> Plan:
        state = ctx.state
        ctx.set_phase("planning")
        ctx.set_agent(self.name, "running", "Designing the implementation plan")
        req = state.requirements or Requirements()
        system = ctx.prompt(
            "supervisor_plan",
            ui_guidelines=UI_GUIDELINES.get(state.options.ui, UI_GUIDELINES["none"]),
            max_tasks=ctx.settings.workflow.max_tasks,
            package_hint=package_name("", state.options.project_name or req.project_name or state.display_name),
        )
        user = self._plan_context(ctx)
        if feedback:
            user += f"\n\nFEEDBACK ON THE PREVIOUS PLAN (address it):\n{feedback}"
        data = await ctx.chat_json(self.name, "supervisor.plan", system, user)
        if not isinstance(data, dict):
            raise AgentError("The Supervisor's plan was not a JSON object")
        plan = self._parse_plan(data, ctx)
        state.plan = plan
        ctx.save("plan")
        ctx.log(self.name, f"Planned {len(plan.tasks)} tasks for package '{plan.package_name}'")
        ctx.set_agent(self.name, "done", f"{len(plan.tasks)} tasks planned")
        return plan

    def _parse_plan(self, data: dict[str, Any], ctx: AgentContext) -> Plan:
        req = ctx.state.requirements or Requirements()
        pkg = package_name(str(data.get("package_name") or ""), req.project_name or ctx.state.display_name)
        tasks: list[Task] = []
        for index, raw in enumerate(data.get("tasks") or []):
            if not isinstance(raw, dict):
                continue
            task_id = re.sub(r"[^A-Za-z0-9_-]", "", str(raw.get("id") or ""))
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,15}", task_id) or any(t.id == task_id for t in tasks):
                task_id = f"T{index + 1}"
                while any(t.id == task_id for t in tasks):
                    task_id += "b"
            files = [fix_package_dir(ctx.workspace.normalize(f), pkg) for f in str_list(raw.get("files"))]
            files = [f for f in files if f and not f.startswith("/") and ".." not in f and ":" not in f]
            tasks.append(Task(
                id=task_id,
                title=str(raw.get("title") or f"Task {index + 1}").strip()[:120],
                description=str(raw.get("description") or "").strip(),
                files=files,
                acceptance=str_list(raw.get("acceptance") or raw.get("acceptance_criteria")),
            ))
        if not tasks:
            raise AgentError("The Supervisor produced a plan with no tasks")
        return Plan(
            package_name=pkg,
            architecture=str(data.get("architecture") or "").strip(),
            tasks=tasks[: ctx.settings.workflow.max_tasks],
            test_strategy=str(data.get("test_strategy") or "").strip(),
            run_instructions=str(data.get("run_instructions") or "").strip(),
        )

    # ------------------------------------------------------------------ summary
    async def summarize(self, ctx: AgentContext) -> str:
        state = ctx.state
        req = state.requirements or Requirements()
        plan = state.plan
        ctx.set_agent(self.name, "running", "Writing the delivery summary")
        last_test = state.test_reports[-1] if state.test_reports else None
        last_review = state.reviews[-1] if state.reviews else None
        lines = [
            f"PROJECT: {req.project_name or state.display_name}",
            f"PACKAGE: {plan.package_name if plan else ''}",
            f"UI: {state.options.ui}",
            f"SUMMARY: {req.summary}",
            f"RUN INSTRUCTIONS FROM THE PLAN: {plan.run_instructions if plan else ''}",
            "ASSUMPTIONS:", *[f"- {a}" for a in req.assumptions],
            "DECISIONS:", *[f"- {c.question} -> {c.answer}" for c in state.clarifications],
            "FILES:", *[f"- {f}" for f in ctx.workspace.list_files()[:60]],
        ]
        if last_test:
            lines.append(
                f"TESTS: {last_test.passed} passed, {last_test.failed} failed, {last_test.errors} errors"
                + (f" ({last_test.note})" if last_test.note else "")
            )
        if last_review:
            lines.append(f"REVIEW: {last_review.verdict}: {last_review.summary}")
        if state.open_issues:
            lines.append("OPEN ISSUES:\n" + "\n".join(f"- {i[:300]}" for i in state.open_issues))
        try:
            summary = await ctx.chat(self.name, "supervisor.summary", ctx.prompt("supervisor_summary"), "\n".join(lines))
        except Exception as exc:  # the summary is helpful but never worth failing a run over
            ctx.log(self.name, f"Couldn't write the summary ({exc}); using a basic one", level="warn")
            summary = f"## {req.project_name or state.display_name}\n\n{req.summary}\n\n" + (
                f"Run: `{plan.run_instructions}`" if plan and plan.run_instructions else ""
            )
        ctx.set_agent(self.name, "done", "Summary ready")
        return summary.strip()
