"""The workflow the Supervisor drives.

    analyze BRD -> (ask the human, only if needed) -> plan -> [optional plan approval]
    -> for each task: task_pipeline (code_search -> coder)  -> commit
    -> quality gates (tester -> reviewer) <-> fix rounds (bounded)
    -> summary -> human approval -> merge agents/work into main -> export

Everything is configurable in ``workflow``: which agents run per task, which gates run, how
many fix rounds are allowed and which approvals are required.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from .agents import AgentContext, AgentError, BaseAgent, create_agent
from .agents.code_search import paths_in
from .agents.supervisor import SupervisorAgent
from .config import ConfigStore
from .events import EventBus
from .hitl import HumanGateway
from .llm import LLMError
from .prompting import PromptLibrary
from .state import SharedState, Task
from .workspace import Workspace, WorkspaceError

log = logging.getLogger("agentcoder.orchestrator")

GATE_PHASES = {"tester": "testing", "reviewer": "reviewing"}


class Orchestrator:
    def __init__(
        self,
        *,
        state: SharedState,
        config: ConfigStore,
        workspace: Workspace,
        bus: EventBus,
        human: HumanGateway,
        persist: Callable[[], None],
    ) -> None:
        self.state = state
        self.config = config
        self.workspace = workspace
        self.bus = bus
        self.human = human
        self.ctx = AgentContext(
            state=state, config=config, workspace=workspace, bus=bus, human=human,
            prompts=PromptLibrary(config.settings.prompts_dir), persist=persist,
        )
        workflow = config.settings.workflow
        self.supervisor = create_agent("supervisor")
        if not isinstance(self.supervisor, SupervisorAgent):
            raise AgentError("The 'supervisor' agent must extend SupervisorAgent")
        self.agents: dict[str, BaseAgent] = {
            name: create_agent(name) for name in dict.fromkeys([*workflow.task_pipeline, *workflow.gates])
        }

    @property
    def workflow(self):
        return self.config.settings.workflow

    def _status(self, status: str) -> None:
        self.state.status = status  # type: ignore[assignment]
        if status in {"completed", "failed", "cancelled", "rejected"}:
            self.state.finished_at = time.time()
        self.ctx.save("status", "finished_at")
        self.bus.emit("run.status", status=status, phase=self.state.phase)

    # ------------------------------------------------------------------ main flow
    async def execute(self) -> None:
        ctx, state = self.ctx, self.state
        try:
            self._status("running")
            ctx.log("supervisor", "Run started")
            await asyncio.to_thread(self.workspace.init, state.options.seed_path)

            ctx.set_phase("analyzing")
            await self.supervisor.analyze(ctx)
            await self.supervisor.clarify(ctx)
            await self.supervisor.plan(ctx)
            if self.workflow.require_plan_approval and not await self._plan_review():
                return

            ctx.set_phase("building")
            for task in [t for t in (state.plan.tasks if state.plan else []) if t.kind == "build"]:
                await self._run_task(task)

            await self._quality_loop()
            if not await self._approval_and_delivery():
                return
            ctx.set_phase("completed")
            self._status("completed")
            ctx.log("supervisor", f"Done. Your tool is in {state.output_path}", level="success")
        except asyncio.CancelledError:
            self.human.cancel_all()
            ctx.log("supervisor", "Run cancelled", level="warn")
            self._status("cancelled")
            raise
        except (LLMError, AgentError, WorkspaceError) as exc:
            state.error = str(exc)
            ctx.log(state.current_agent or "supervisor", str(exc), level="error")
            self._status("failed")
        except Exception as exc:  # pragma: no cover - last-resort safety net
            log.exception("Run %s crashed", state.run_id)
            state.error = f"{type(exc).__name__}: {exc}"
            ctx.log("supervisor", f"Unexpected error: {state.error}", level="error")
            self._status("failed")
        finally:
            for name, agent_state in state.agents.items():
                if agent_state.status in {"running", "waiting"}:
                    ctx.set_agent(name, "idle", "")
            ctx.save("agents", "status")

    # ------------------------------------------------------------------ steps
    async def _plan_review(self) -> bool:
        ctx, state = self.ctx, self.state
        for _round in range(3):
            ctx.set_phase("plan_review")
            response = await self.human.ask(
                kind="plan_approval", agent="supervisor", title="Review the plan",
                message="Approve the plan to start building, or tell the Supervisor what to change.",
                details={"plan": state.plan.model_dump(mode="json") if state.plan else {}},
            )
            decision = response.get("decision")
            if decision == "approve":
                ctx.log("human", "Approved the plan")
                return True
            if decision == "reject":
                ctx.log("human", "Rejected the plan", level="warn")
                self._status("rejected")
                return False
            comment = str(response.get("comment") or "Please revise the plan.")
            ctx.log("human", f"Asked for plan changes: {comment}")
            await self.supervisor.plan(ctx, feedback=comment)
        return True

    async def _run_task(self, task: Task) -> None:
        ctx = self.ctx
        task.status = "in_progress"
        ctx.save("plan")
        for name in self.workflow.task_pipeline:
            result = await self.agents[name].run(ctx, task)
            if result.status == "failed":
                task.status = "failed"
                task.notes = result.summary
                ctx.log(name, f"{task.id} failed: {result.summary}", level="error")
                break
        else:
            task.status = "done"
        ctx.save("plan")
        sha = await asyncio.to_thread(self.workspace.commit, f"{task.id}: {task.title}")
        if sha:
            ctx.log("supervisor", f"Committed {task.id} to {self.workspace.WORK_BRANCH} ({sha})", level="muted")

    async def _quality_loop(self, initial_feedback: list[str] | None = None) -> bool:
        """Run the gates; on a block, run a fix round and try again. Returns True when clean."""
        ctx, state = self.ctx, self.state
        budget = self.workflow.max_fix_iterations + (1 if initial_feedback else 0)
        fixes = 0
        pending = list(initial_feedback or [])
        while True:
            if pending:
                if fixes >= budget:
                    state.open_issues = pending
                    state.warnings.append(f"Stopped after {fixes} fix round(s) with issues still open.")
                    ctx.save("open_issues", "warnings")
                    ctx.log("supervisor", "Fix-round limit reached; handing over to you with the open issues", level="warn")
                    return False
                fixes += 1
                state.iteration += 1
                state.feedback = pending
                fix_task = Task(
                    id=f"FIX{state.iteration}", kind="fix", title=f"Fix round {state.iteration}",
                    description="Resolve the feedback from the quality gates.",
                    files=paths_in("\n".join(pending), ctx),
                )
                if state.plan:
                    state.plan.tasks.append(fix_task)
                ctx.save("iteration", "feedback", "plan")
                ctx.set_phase("fixing")
                ctx.log("supervisor", f"Routing feedback to the Coder (fix round {state.iteration})")
                await self._run_task(fix_task)
                pending = []

            blocked: list[str] = []
            for name in self.workflow.gates:
                ctx.set_phase(GATE_PHASES.get(name, name))
                result = await self.agents[name].run(ctx, None)
                if result.status == "blocked":
                    blocked.extend(result.feedback or [result.summary])
                    if self.workflow.short_circuit_gates:
                        break
            if not blocked:
                state.feedback = []
                state.open_issues = []
                ctx.save("feedback", "open_issues")
                return True
            pending = blocked

    async def _approval_and_delivery(self) -> bool:
        ctx, state = self.ctx, self.state
        while True:
            ctx.set_phase("summarizing")
            state.summary = await self.supervisor.summarize(ctx)
            ctx.save("summary")
            if not self.workflow.require_merge_approval:
                break
            ctx.set_phase("awaiting_approval")
            stats = await asyncio.to_thread(self.workspace.diff_stats)
            last_test = state.test_reports[-1] if state.test_reports else None
            last_review = state.reviews[-1] if state.reviews else None
            ctx.set_agent("supervisor", "waiting", "Waiting for your approval to merge")
            ctx.log("supervisor", "Work is ready for your review", level="attention")
            response = await self.human.ask(
                kind="merge_approval", agent="supervisor", title="Ready for your review",
                message="The agents have finished. Review the changes, then approve to merge them into main.",
                details={
                    "stats": stats,
                    "tests": last_test.model_dump(mode="json", exclude={"output"}) if last_test else None,
                    "review": last_review.model_dump(mode="json") if last_review else None,
                    "open_issues": state.open_issues,
                    "summary": state.summary,
                },
            )
            decision = response.get("decision")
            comment = str(response.get("comment") or "").strip()
            state.approval = {"decision": decision, "comment": comment, "at": time.time()}
            ctx.save("approval")
            if decision == "approve":
                ctx.log("human", "Approved the merge" + (f": {comment}" if comment else ""), level="success")
                break
            if decision == "reject":
                ctx.log("human", "Rejected the work" + (f": {comment}" if comment else ""), level="warn")
                ctx.set_agent("supervisor", "done", "Rejected by you")
                ctx.set_phase("rejected")
                self._status("rejected")
                return False
            ctx.log("human", f"Requested changes: {comment or '(no details)'}")
            await self._quality_loop([f"Human reviewer requested changes: {comment or 'Please improve the implementation.'}"])

        ctx.set_phase("merging")
        ctx.set_agent("supervisor", "running", "Merging into main")
        name = state.display_name
        merged = await asyncio.to_thread(self.workspace.merge_to_main, f"Merge agents/work: {name} (approved)")
        if merged:
            ctx.log("supervisor", f"Merged {self.workspace.WORK_BRANCH} into {self.workspace.MAIN_BRANCH}")
        package = state.plan.package_name if state.plan else "project"
        destination = self.config.output_dir / f"{package}-{state.run_id}"
        exported = await asyncio.to_thread(self.workspace.export, destination)
        state.merged = True
        state.output_path = str(exported)
        ctx.save("merged", "output_path")
        ctx.set_agent("supervisor", "done", "Delivered")
        return True
