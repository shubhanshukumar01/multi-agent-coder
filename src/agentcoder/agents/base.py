"""Agent base class, the agent registry and the context every agent works through.

An agent is a small class with one async ``run(ctx, task)`` method. Everything it needs
(shared state, workspace, LLM access, the human gateway, logging to the live UI) comes from
:class:`AgentContext`, so custom agents stay short. Register one with ``@register_agent`` or
through ``custom_agents`` in the config, then add its name to ``workflow.task_pipeline`` or
``workflow.gates``.
"""

from __future__ import annotations

import importlib
import importlib.util
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from ..config import ConfigStore, ModelChoice, Settings
from ..events import EventBus
from ..hitl import HumanGateway
from ..jsonutil import extract_json
from ..llm import ChatMessage, LLMError, LLMProvider, create_provider
from ..prompting import PromptLibrary
from ..state import AgentState, FileChange, SharedState, Usage
from ..workspace import Workspace


class AgentError(RuntimeError):
    """An agent could not complete its job."""


class AgentResult(BaseModel):
    status: Literal["ok", "blocked", "failed", "skipped"] = "ok"
    summary: str = ""
    feedback: list[str] = Field(default_factory=list)
    """For gates: what the Coder must fix. Non-empty feedback with status 'blocked' triggers a fix round."""
    data: dict[str, Any] = Field(default_factory=dict)


class AgentContext:
    def __init__(
        self,
        *,
        state: SharedState,
        config: ConfigStore,
        workspace: Workspace,
        bus: EventBus,
        human: HumanGateway,
        prompts: PromptLibrary,
        persist: Callable[[], None],
    ) -> None:
        self.state = state
        self.config = config
        self.workspace = workspace
        self.bus = bus
        self.human = human
        self.prompts = prompts
        self._persist = persist

    # ------------------------------------------------------------------ state & events
    @property
    def settings(self) -> Settings:
        return self.config.settings

    def save(self, *keys: str) -> None:
        """Persist state and push the given top-level fields to live clients."""
        self.state.updated_at = time.time()
        self._persist()
        if keys:
            patch = self.state.model_dump(mode="json", include=set(keys) | {"updated_at"})
            self.bus.emit("state.patch", persist=False, patch=patch)

    def set_phase(self, phase: str) -> None:
        self.state.phase = phase
        self.save("phase")
        self.bus.emit("run.status", status=self.state.status, phase=phase)

    def set_agent(self, agent: str, status: str, message: str = "") -> None:
        self.state.agents[agent] = AgentState(status=status, message=message)  # type: ignore[arg-type]
        if status in {"running", "waiting"}:
            self.state.current_agent = agent
        elif self.state.current_agent == agent:
            self.state.current_agent = None
        self.save("agents", "current_agent")
        self.bus.emit("agent.status", agent, status=status, message=message)

    def log(self, agent: str | None, message: str, level: str = "info", **extra: Any) -> None:
        self.bus.emit("agent.log", agent, message=message, level=level, **extra)

    def prompt(self, name: str, **variables: Any) -> str:
        return self.prompts.get(name, **variables)

    # ------------------------------------------------------------------ files
    def write_file(self, path: str, content: str, *, agent: str, task_id: str = "") -> FileChange | None:
        change = self.workspace.write(path, content)
        return self._record_change(change, agent, task_id)

    def delete_file(self, path: str, *, agent: str, task_id: str = "") -> FileChange | None:
        change = self.workspace.delete(path)
        return self._record_change(change, agent, task_id)

    def _record_change(self, change: dict[str, Any] | None, agent: str, task_id: str) -> FileChange | None:
        if change is None:
            return None
        record = FileChange(agent=agent, task_id=task_id, iteration=self.state.iteration, **change)
        self.state.files_changed.append(record)
        self.save("files_changed")
        self.bus.emit(
            "file.changed", agent, path=record.path, action=record.action,
            additions=record.additions, deletions=record.deletions, task_id=task_id,
        )
        return record

    # ------------------------------------------------------------------ LLM access
    def model_for(self, agent: str) -> ModelChoice:
        return self.config.resolve_model(agent, self.state.options.model)

    def provider(self, name: str) -> LLMProvider:
        return create_provider(name, self.config.provider_settings(name))

    async def chat(
        self,
        agent: str,
        purpose: str,
        system: str,
        user: str,
        *,
        json_mode: bool = False,
        stream: bool = True,
        max_tokens: int | None = None,
    ) -> str:
        """Call the agent's model, streaming tokens to the live view, and track usage."""
        choice = self.model_for(agent)
        provider = self.provider(choice.provider)
        call_id = uuid.uuid4().hex[:8]
        self.bus.emit(
            "llm.start", agent, persist=False, call_id=call_id, purpose=purpose,
            provider=provider.label, model=choice.model,
        )
        buffer: list[str] = []
        last_flush = [time.monotonic()]

        def flush() -> None:
            if buffer:
                self.bus.emit("llm.delta", agent, persist=False, call_id=call_id, text="".join(buffer))
                buffer.clear()
            last_flush[0] = time.monotonic()

        def on_token(delta: str) -> None:
            buffer.append(delta)
            if time.monotonic() - last_flush[0] > 0.08:
                flush()

        started = time.monotonic()
        try:
            response = await provider.complete(
                [ChatMessage("user", user)],
                model=choice.model,
                system=system,
                temperature=choice.temperature,
                max_tokens=max_tokens or choice.max_tokens,
                json_mode=json_mode,
                on_token=on_token if stream else None,
                purpose=purpose,
            )
        except LLMError as exc:
            flush()
            self.bus.emit("llm.end", agent, call_id=call_id, purpose=purpose, model=choice.model, ok=False, error=str(exc))
            raise
        flush()
        elapsed = time.monotonic() - started
        usage = self.state.usage.setdefault(agent, Usage())
        usage.calls += 1
        usage.input_tokens += response.input_tokens
        usage.output_tokens += response.output_tokens
        usage.seconds = round(usage.seconds + elapsed, 2)
        self.bus.emit(
            "llm.end", agent, call_id=call_id, purpose=purpose, provider=provider.label, model=choice.model, ok=True,
            input_tokens=response.input_tokens, output_tokens=response.output_tokens, seconds=round(elapsed, 1),
        )
        self.save("usage")
        return response.text

    async def chat_json(self, agent: str, purpose: str, system: str, user: str, **kwargs: Any) -> Any:
        text = await self.chat(agent, purpose, system, user, json_mode=True, **kwargs)
        try:
            return extract_json(text)
        except ValueError:
            self.log(agent, "The reply wasn't valid JSON, asking again", level="warn")
        retry = (
            user + "\n\nIMPORTANT: your previous reply could not be parsed. "
            "Reply with ONLY one valid JSON object: no prose, no code fences."
        )
        text = await self.chat(agent, purpose, system, retry, json_mode=True, **kwargs)
        try:
            return extract_json(text)
        except ValueError as exc:
            raise AgentError(f"{agent} did not return valid JSON: {exc}") from exc


class BaseAgent(ABC):
    name: ClassVar[str] = "agent"
    title: ClassVar[str] = "Agent"
    description: ClassVar[str] = ""
    icon: ClassVar[str] = "sparkles"
    color: ClassVar[str] = "blue"

    @abstractmethod
    async def run(self, ctx: AgentContext, task: Any = None) -> AgentResult:
        """Do the agent's job. ``task`` is the current plan task for pipeline agents, ``None`` for gates."""

    @classmethod
    def info(cls) -> dict[str, str]:
        return {"name": cls.name, "title": cls.title, "description": cls.description, "icon": cls.icon, "color": cls.color}


AGENT_REGISTRY: dict[str, type[BaseAgent]] = {}


def register_agent(cls: type[BaseAgent]) -> type[BaseAgent]:
    AGENT_REGISTRY[cls.name] = cls
    return cls


def _import_target(target: str) -> Any:
    module_ref, _, attr = target.rpartition(":")
    if not module_ref or not attr:
        raise ValueError(f"Expected 'module:Class' or 'path/to/file.py:Class', got {target!r}")
    if module_ref.endswith(".py"):
        path = Path(module_ref).expanduser().resolve()
        spec = importlib.util.spec_from_file_location(f"agentcoder_custom_{path.stem}", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    else:
        module = importlib.import_module(module_ref)
    return getattr(module, attr)


def load_custom_agents(spec: dict[str, str]) -> None:
    for name, target in (spec or {}).items():
        cls = _import_target(target)
        if not (isinstance(cls, type) and issubclass(cls, BaseAgent)):
            raise TypeError(f"{target} is not a BaseAgent subclass")
        if cls.name == BaseAgent.name:
            cls.name = name
        elif cls.name != name:
            raise ValueError(f"custom_agents key '{name}' must match {cls.__name__}.name ('{cls.name}')")
        AGENT_REGISTRY[name] = cls


def create_agent(name: str) -> BaseAgent:
    cls = AGENT_REGISTRY.get(name)
    if cls is None:
        raise AgentError(f"Unknown agent '{name}'. Registered: {', '.join(sorted(AGENT_REGISTRY))}")
    return cls()
